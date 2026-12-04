"""Hard spending limits for the live AI analyst, enforced in Postgres.

Money is counted in millionths of a dollar (integers). A model rate given in dollars per million
tokens is therefore the same number as micro-dollars per token, so cost = tokens * rate.

Before each model call we reserve the worst-case cost with one conditional UPDATE per period
(day and month). If either UPDATE would push spent + reserved over the cap, nothing is reserved.
After the call we settle: the reservation is released and the real cost is added to spent.
Budgets reset by UTC day and calendar month because each period is its own row.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import os
from uuid import UUID, uuid4

import psycopg

STALE_RESERVATION_MINUTES = 5
HEADROOM = Decimal("0.95")
MICRO = Decimal(1_000_000)


class BudgetUnavailable(RuntimeError):
    """The budget tables could not be reached. Live AI stays off when this happens."""


def _positive(name, default=None):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        raw = default
    if raw is None:
        return None
    try:
        value = Decimal(raw.strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() and value > 0 else None


@dataclass(frozen=True)
class AIConfig:
    daily_usd: Decimal | None = None
    monthly_usd: Decimal | None = None
    input_usd_per_million: Decimal | None = None
    output_usd_per_million: Decimal | None = None
    session_questions: int = 5

    @classmethod
    def from_env(cls):
        questions = _positive("PROPINTEL_AI_SESSION_QUESTIONS", "5")
        return cls(
            daily_usd=_positive("PROPINTEL_AI_DAILY_USD", "0.10"),
            monthly_usd=_positive("PROPINTEL_AI_MONTHLY_USD", "3.00"),
            input_usd_per_million=_positive("PROPINTEL_INPUT_USD_PER_MILLION"),
            output_usd_per_million=_positive("PROPINTEL_OUTPUT_USD_PER_MILLION"),
            session_questions=int(questions) if questions is not None and questions == questions.to_integral_value() else 0,
        )

    def problems(self):
        """Names of settings that are missing, zero or negative. Live mode needs this to be empty."""
        names = {
            "PROPINTEL_AI_DAILY_USD": self.daily_usd, "PROPINTEL_AI_MONTHLY_USD": self.monthly_usd,
            "PROPINTEL_INPUT_USD_PER_MILLION": self.input_usd_per_million,
            "PROPINTEL_OUTPUT_USD_PER_MILLION": self.output_usd_per_million,
        }
        found = [name for name, value in names.items() if value is None or value <= 0]
        if self.session_questions < 1:
            found.append("PROPINTEL_AI_SESSION_QUESTIONS")
        return found

    @property
    def ready(self):
        return not self.problems()

    def cost_micro(self, input_tokens, output_tokens):
        """Cost of a call, rounded up to the next micro-dollar."""
        total = Decimal(input_tokens) * self.input_usd_per_million + Decimal(output_tokens) * self.output_usd_per_million
        return int(total.to_integral_value(rounding="ROUND_CEILING"))

    def caps_micro(self):
        """Effective caps: 5% below the configured amounts, so estimates that run a little low cannot cross them."""
        return int(self.daily_usd * MICRO * HEADROOM), int(self.monthly_usd * MICRO * HEADROOM)


@dataclass(frozen=True)
class Reservation:
    reservation_id: UUID
    day: date
    month: date
    cost_micro: int


def utc_now():
    return datetime.now(timezone.utc)


class Budget:
    def __init__(self, dsn, config, clock=utc_now):
        self.dsn = dsn
        self.config = config
        self.clock = clock

    def _connect(self):
        if not self.dsn:
            raise BudgetUnavailable("Budget database is not configured")
        return psycopg.connect(self.dsn, connect_timeout=3, options="-c statement_timeout=3000")

    def _periods(self):
        today = self.clock().astimezone(timezone.utc).date()
        return today, today.replace(day=1)

    # ------------------------------------------------------------------ reserve and settle
    def reserve(self, input_tokens, output_tokens):
        """Reserve the worst-case cost. Returns a Reservation, or None when a cap would be passed."""
        if not self.config.ready:
            return None
        cost = max(1, self.config.cost_micro(input_tokens, output_tokens))
        day, month = self._periods()
        day_cap, month_cap = self.config.caps_micro()
        try:
            with self._connect() as conn:
                self._sweep(conn)
                for kind, start in (("day", day), ("month", month)):
                    conn.execute(
                        "INSERT INTO app.ai_budget (period_kind, period_start) VALUES (%s, %s) "
                        "ON CONFLICT DO NOTHING", (kind, start))
                # Always lock the day row first, then the month row, so parallel callers cannot deadlock.
                for kind, start, cap in (("day", day, day_cap), ("month", month, month_cap)):
                    done = conn.execute(
                        "UPDATE app.ai_budget SET reserved_micro = reserved_micro + %s, updated_at = now() "
                        "WHERE period_kind = %s AND period_start = %s "
                        "AND spent_micro + reserved_micro + %s <= %s",
                        (cost, kind, start, cost, cap))
                    if done.rowcount != 1:
                        conn.rollback()
                        return None
                reservation = Reservation(uuid4(), day, month, cost)
                conn.execute(
                    "INSERT INTO app.ai_reservations (reservation_id, day, month, cost_micro) VALUES (%s, %s, %s, %s)",
                    (reservation.reservation_id, day, month, cost))
                return reservation
        except psycopg.Error:
            raise BudgetUnavailable("Budget database unavailable") from None

    def settle(self, reservation, actual_micro):
        """Release the reservation and charge the actual cost (zero when nothing was billed)."""
        actual = max(0, int(actual_micro))
        try:
            with self._connect() as conn:
                self._settle(conn, reservation.reservation_id, reservation.day, reservation.month,
                             reservation.cost_micro, actual)
        except psycopg.Error:
            raise BudgetUnavailable("Budget database unavailable") from None

    @staticmethod
    def _settle(conn, reservation_id, day, month, cost, actual):
        marked = conn.execute(
            "UPDATE app.ai_reservations SET settled_at = now() WHERE reservation_id = %s AND settled_at IS NULL",
            (reservation_id,))
        if marked.rowcount != 1:
            return  # already settled
        for kind, start in (("day", day), ("month", month)):
            conn.execute(
                "UPDATE app.ai_budget SET reserved_micro = greatest(reserved_micro - %s, 0), "
                "spent_micro = spent_micro + %s, updated_at = now() WHERE period_kind = %s AND period_start = %s",
                (cost, actual, kind, start))

    def _sweep(self, conn):
        """A reservation nobody settled (crash, restart) is charged in full once it is stale."""
        stale = conn.execute(
            "SELECT reservation_id, day, month, cost_micro FROM app.ai_reservations "
            "WHERE settled_at IS NULL AND created_at < now() - make_interval(mins => %s) LIMIT 20",
            (STALE_RESERVATION_MINUTES,)).fetchall()
        for reservation_id, day, month, cost in stale:
            self._settle(conn, reservation_id, day, month, cost, cost)

    # ------------------------------------------------------------------ status
    def remaining_micro(self):
        """Smallest remaining room today or this month, counting reservations as spent."""
        day, month = self._periods()
        day_cap, month_cap = self.config.caps_micro()
        try:
            with self._connect() as conn:
                rows = {kind: used for kind, used in conn.execute(
                    "SELECT period_kind, spent_micro + reserved_micro FROM app.ai_budget "
                    "WHERE (period_kind, period_start) IN (('day', %s), ('month', %s))", (day, month))}
        except psycopg.Error:
            raise BudgetUnavailable("Budget database unavailable") from None
        return min(day_cap - rows.get("day", 0), month_cap - rows.get("month", 0))

    def band(self, minimum_call_tokens=(4000, 900)):
        """'available' while one more small call still fits, otherwise 'used up'."""
        if not self.config.ready:
            return "used up"
        return "available" if self.remaining_micro() >= self.config.cost_micro(*minimum_call_tokens) else "used up"

    # ------------------------------------------------------------------ per-session question cap
    def take_question(self, session_id):
        """Count one question for this session today. False when the session already used its quota."""
        day, _ = self._periods()
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "INSERT INTO app.ai_session_usage (session_id, day, questions) VALUES (%s, %s, 1) "
                    "ON CONFLICT (session_id, day) DO UPDATE SET questions = app.ai_session_usage.questions + 1 "
                    "WHERE app.ai_session_usage.questions < %s RETURNING questions",
                    (session_id, day, self.config.session_questions)).fetchone()
                return row is not None
        except psycopg.Error:
            raise BudgetUnavailable("Budget database unavailable") from None

    def give_back_question(self, session_id):
        day, _ = self._periods()
        try:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE app.ai_session_usage SET questions = greatest(questions - 1, 0) "
                    "WHERE session_id = %s AND day = %s", (session_id, day))
        except psycopg.Error:
            raise BudgetUnavailable("Budget database unavailable") from None


def estimate_input_tokens(request_bytes):
    """True worst case: one token per byte of the request (a token is never shorter than a byte)."""
    return request_bytes + 50
