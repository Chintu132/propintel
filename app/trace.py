
"""Append-only trace storage. Each operation uses a server-owned session ID."""
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb


class TraceUnavailable(RuntimeError):
    pass


@dataclass
class TraceRun:
    session_id: UUID = field(default_factory=uuid4)
    run_id: UUID = field(default_factory=uuid4)
    ordinal: int = 0


class TraceStore:
    def __init__(self, dsn):
        self.dsn = dsn

    def _connection(self):
        if not self.dsn:
            raise TraceUnavailable("Trace database unavailable")
        return psycopg.connect(self.dsn, connect_timeout=3, options="-c statement_timeout=2000")

    @staticmethod
    def _scope(connection, run):
        if connection.execute("SELECT current_user").fetchone() != ("propintel_writer",):
            raise TraceUnavailable("Trace database role rejected")
        connection.execute("SELECT set_config('propintel.session_id', %s, true)", (str(run.session_id),))

    def start(self):
        run = TraceRun()
        try:
            with self._connection() as connection:
                self._scope(connection, run)
                # Confirm the structured trace migration before enabling any provider call.
                connection.execute("SELECT detail FROM trace.steps LIMIT 0")
                connection.execute("INSERT INTO trace.sessions (session_id) VALUES (%s)", (run.session_id,))
                connection.execute(
                    "INSERT INTO trace.runs (session_id, run_id) VALUES (%s, %s)",
                    (run.session_id, run.run_id),
                )
        except psycopg.Error:
            raise TraceUnavailable("Trace database unavailable") from None
        return run

    def append(self, run, kind, detail):
        try:
            with self._connection() as connection:
                self._scope(connection, run)
                connection.execute(
                    "INSERT INTO trace.steps (session_id, run_id, ordinal, kind, detail) VALUES (%s, %s, %s, %s, %s)",
                    (run.session_id, run.run_id, run.ordinal + 1, kind, Jsonb(detail)),
                )
        except psycopg.Error:
            raise TraceUnavailable("Trace database unavailable") from None
        run.ordinal += 1

    def steps(self, run):
        try:
            with self._connection() as connection:
                self._scope(connection, run)
                rows = connection.execute(
                    "SELECT ordinal, kind, detail FROM trace.steps WHERE session_id=%s AND run_id=%s ORDER BY ordinal",
                    (run.session_id, run.run_id),
                ).fetchall()
        except psycopg.Error:
            raise TraceUnavailable("Trace readback unavailable") from None
        return [
            {"run_id": str(run.run_id), "ordinal": ordinal, "kind": kind, "detail": detail}
            for ordinal, kind, detail in rows
        ]
