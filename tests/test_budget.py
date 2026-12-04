from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.budget import AIConfig, Budget

# One million tokens cost exactly $1 in and $2 out, so a call of (1000 in, 500 out) costs 2000 micro-dollars.
RATES = dict(input_usd_per_million=Decimal(1), output_usd_per_million=Decimal(2), session_questions=3)
CALL = (1000, 500)


def config(daily="0.01", monthly="0.05", **extra):
    """Caps given as the effective amounts; the configured caps are 5% higher because of the headroom."""
    raised = lambda value: Decimal(value) / Decimal("0.95") + Decimal("0.0000005")
    return AIConfig(daily_usd=raised(daily), monthly_usd=raised(monthly), **{**RATES, **extra})


def row(admin, kind, start):
    admin.rollback()
    return admin.execute("SELECT spent_micro, reserved_micro FROM app.ai_budget WHERE period_kind=%s "
                         "AND period_start=%s", (kind, start)).fetchone()


def test_cost_math_rounds_up_to_the_next_micro_dollar():
    cfg = AIConfig(daily_usd=Decimal(1), monthly_usd=Decimal(1), input_usd_per_million=Decimal("0.15"),
                   output_usd_per_million=Decimal("0.60"))
    assert cfg.cost_micro(1000, 500) == 450
    assert cfg.cost_micro(1, 0) == 1  # 0.15 micro-dollars rounds up
    assert cfg.caps_micro() == (950_000, 950_000)  # 5% headroom below each cap


def test_reserve_then_settle_to_actual_cost(settings, admin, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(), clock)
    reservation = budget.reserve(*CALL)
    assert reservation.cost_micro == 2000
    assert row(admin, "day", clock.now.date()) == (0, 2000)
    assert row(admin, "month", clock.now.date().replace(day=1)) == (0, 2000)
    budget.settle(reservation, 1300)  # the call used fewer tokens than the worst case
    assert row(admin, "day", clock.now.date()) == (1300, 0)
    assert row(admin, "month", clock.now.date().replace(day=1)) == (1300, 0)
    budget.settle(reservation, 1300)  # settling twice changes nothing
    assert row(admin, "day", clock.now.date()) == (1300, 0)


def test_failed_call_without_billing_releases_everything(settings, admin, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(), clock)
    budget.settle(budget.reserve(*CALL), 0)
    assert row(admin, "day", clock.now.date()) == (0, 0)


def test_cap_is_enforced_with_spent_and_reserved_together(settings, admin, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(daily="0.005"), clock)  # 5000 micro-dollars: two calls fit
    first, second = budget.reserve(*CALL), budget.reserve(*CALL)
    assert first and second and budget.reserve(*CALL) is None
    budget.settle(first, 2000)
    assert budget.reserve(*CALL) is None  # 2000 spent + 2000 reserved + 2000 would be 6000
    budget.settle(second, 500)
    assert budget.reserve(*CALL) is not None  # 2500 spent + 2000 fits again
    assert budget.band((1000, 500)) in ("available", "used up")


def test_month_cap_blocks_even_when_the_day_has_room(settings, admin, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(daily="0.01", monthly="0.004"), clock)
    for _ in range(2):
        budget.settle(budget.reserve(*CALL), 2000)
    assert budget.reserve(*CALL) is None
    # a refused reservation must not leave anything reserved on the day row
    assert row(admin, "day", clock.now.date())[1] == 0


def test_day_resets_by_utc_date_and_month_by_calendar_month(settings, admin, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(daily="0.004", monthly="0.008"), clock)
    for _ in range(2):
        budget.settle(budget.reserve(*CALL), 2000)
    assert budget.reserve(*CALL) is None  # day used up
    clock.now += timedelta(days=1)
    for _ in range(2):
        budget.settle(budget.reserve(*CALL), 2000)  # new day, month total now 8000
    assert budget.reserve(*CALL) is None  # month used up
    clock.now = datetime(2031, 4, 1, 0, 0, 1, tzinfo=timezone.utc)
    assert budget.reserve(*CALL) is not None  # new month and new day


def test_just_before_and_after_utc_midnight(settings, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(daily="0.002"), clock)
    clock.now = datetime(2031, 3, 15, 23, 59, 59, tzinfo=timezone.utc)
    budget.settle(budget.reserve(*CALL), 2000)
    assert budget.reserve(*CALL) is None
    clock.now = datetime(2031, 3, 16, 0, 0, 0, tzinfo=timezone.utc)
    assert budget.reserve(*CALL) is not None


def test_many_parallel_reservations_never_pass_the_cap(settings, admin, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(daily="0.02"), clock)  # 20000: exactly ten calls
    with ThreadPoolExecutor(max_workers=24) as pool:
        results = list(pool.map(lambda _: budget.reserve(*CALL), range(60)))
    granted = [r for r in results if r is not None]
    assert len(granted) == 10
    spent, reserved = row(admin, "day", clock.now.date())
    assert spent + reserved == 20000
    for reservation in granted:
        budget.settle(reservation, 100)
    assert row(admin, "day", clock.now.date()) == (1000, 0)


def test_parallel_reservations_respect_the_month_cap_too(settings, admin, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(daily="1", monthly="0.012"), clock)  # six calls
    with ThreadPoolExecutor(max_workers=16) as pool:
        granted = [r for r in pool.map(lambda _: budget.reserve(*CALL), range(40)) if r]
    assert len(granted) == 6
    assert row(admin, "month", clock.now.date().replace(day=1)) == (0, 12000)
    assert row(admin, "day", clock.now.date()) == (0, 12000)  # a refusal rolls back its day increment


def test_unsettled_reservations_are_charged_in_full_when_stale(settings, admin, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(daily="0.01"), clock)
    stale = budget.reserve(*CALL)
    admin.execute("UPDATE app.ai_reservations SET created_at = now() - interval '10 minutes' "
                  "WHERE reservation_id = %s", (stale.reservation_id,))
    admin.commit()
    budget.reserve(*CALL)  # sweeping happens before the new reservation
    assert row(admin, "day", clock.now.date()) == (2000, 2000)


def test_band_reports_available_until_a_small_call_no_longer_fits(settings, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(daily="0.0105"), clock)
    assert budget.band() == "available"
    budget.settle(budget.reserve(1000, 500), 10_000)
    assert budget.band() == "used up"


@pytest.mark.parametrize("env", [
    {},
    {"PROPINTEL_INPUT_USD_PER_MILLION": "1"},
    {"PROPINTEL_OUTPUT_USD_PER_MILLION": "1"},
    {"PROPINTEL_INPUT_USD_PER_MILLION": "0", "PROPINTEL_OUTPUT_USD_PER_MILLION": "1"},
    {"PROPINTEL_INPUT_USD_PER_MILLION": "-1", "PROPINTEL_OUTPUT_USD_PER_MILLION": "1"},
    {"PROPINTEL_INPUT_USD_PER_MILLION": "abc", "PROPINTEL_OUTPUT_USD_PER_MILLION": "1"},
    {"PROPINTEL_INPUT_USD_PER_MILLION": "1", "PROPINTEL_OUTPUT_USD_PER_MILLION": "1", "PROPINTEL_AI_DAILY_USD": "0"},
    {"PROPINTEL_INPUT_USD_PER_MILLION": "1", "PROPINTEL_OUTPUT_USD_PER_MILLION": "1", "PROPINTEL_AI_MONTHLY_USD": "-3"},
    {"PROPINTEL_INPUT_USD_PER_MILLION": "1", "PROPINTEL_OUTPUT_USD_PER_MILLION": "1", "PROPINTEL_AI_SESSION_QUESTIONS": "0"},
    {"PROPINTEL_INPUT_USD_PER_MILLION": "1", "PROPINTEL_OUTPUT_USD_PER_MILLION": "1", "PROPINTEL_AI_SESSION_QUESTIONS": "2.5"},
    {"PROPINTEL_INPUT_USD_PER_MILLION": "NaN", "PROPINTEL_OUTPUT_USD_PER_MILLION": "1"},
])
def test_missing_or_bad_configuration_disables_live_mode(monkeypatch, settings, env):
    for name in ("PROPINTEL_INPUT_USD_PER_MILLION", "PROPINTEL_OUTPUT_USD_PER_MILLION", "PROPINTEL_AI_DAILY_USD",
                 "PROPINTEL_AI_MONTHLY_USD", "PROPINTEL_AI_SESSION_QUESTIONS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    cfg = AIConfig.from_env()
    assert not cfg.ready and cfg.problems()
    assert Budget(settings.writer_dsn, cfg).reserve(1000, 500) is None
    assert Budget(settings.writer_dsn, cfg).band() == "used up"


def test_defaults_are_ten_cents_a_day_three_dollars_a_month_five_questions(monkeypatch):
    for name in ("PROPINTEL_AI_DAILY_USD", "PROPINTEL_AI_MONTHLY_USD", "PROPINTEL_AI_SESSION_QUESTIONS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PROPINTEL_INPUT_USD_PER_MILLION", "0.15")
    monkeypatch.setenv("PROPINTEL_OUTPUT_USD_PER_MILLION", "0.60")
    cfg = AIConfig.from_env()
    assert cfg.ready and (cfg.daily_usd, cfg.monthly_usd, cfg.session_questions) == (Decimal("0.10"), Decimal("3.00"), 5)


def test_session_question_cap_is_per_session_and_day(settings, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(), clock)  # three questions
    mine, other = uuid4(), uuid4()
    assert [budget.take_question(mine) for _ in range(4)] == [True, True, True, False]
    assert budget.take_question(other) is True
    budget.give_back_question(mine)
    assert budget.take_question(mine) is True and budget.take_question(mine) is False
    clock.now += timedelta(days=1)
    assert budget.take_question(mine) is True


def test_session_cap_holds_under_parallel_requests(settings, clock, ai_clean):
    budget = Budget(settings.writer_dsn, config(session_questions=3), clock)
    session = uuid4()
    with ThreadPoolExecutor(max_workers=12) as pool:
        taken = list(pool.map(lambda _: budget.take_question(session), range(30)))
    assert taken.count(True) == 3


def _reserve_in_own_process(args):
    # Runs in a separate OS process, like a separate Cloud Run instance with its own connections.
    dsn, day_iso, tries = args
    from datetime import date, datetime, timezone
    from app.budget import Budget
    when = datetime.combine(date.fromisoformat(day_iso), datetime.min.time(), tzinfo=timezone.utc)
    budget = Budget(dsn, config(daily="0.02"), lambda: when)
    return sum(1 for _ in range(tries) if budget.reserve(*CALL) is not None)


def test_separate_processes_share_one_cap(settings, admin, clock, ai_clean):
    import multiprocessing
    day = clock.now.date()
    with multiprocessing.get_context("spawn").Pool(4) as pool:
        granted = sum(pool.map(_reserve_in_own_process, [(settings.writer_dsn, day.isoformat(), 15)] * 4))
    assert granted == 10  # 60 attempts from 4 processes, room for exactly 10
    spent, reserved = row(admin, "day", day)
    assert spent + reserved == 20000
