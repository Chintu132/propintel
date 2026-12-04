import psycopg

from app.config import Settings

# A hosted database that has been idle may need a few seconds to wake up.
CONNECT_TIMEOUT = 10


def database_ready(settings: Settings) -> bool:
    if not settings.reader_dsn or not settings.writer_dsn:
        return False

    connection_options = {
        "connect_timeout": CONNECT_TIMEOUT,
        "options": "-c statement_timeout=2000",
    }
    try:
        with psycopg.connect(settings.reader_dsn, **connection_options) as reader:
            reader_ready = reader.execute(
                """
                SELECT current_user = 'propintel_reader'
                    AND has_schema_privilege(current_user, 'analytics', 'USAGE')
                    AND NOT has_schema_privilege(current_user, 'analytics', 'CREATE')
                    AND NOT has_schema_privilege(current_user, 'app', 'USAGE')
                """
            ).fetchone() == (True,)
        if not reader_ready:
            return False

        with psycopg.connect(settings.writer_dsn, **connection_options) as writer:
            return writer.execute(
                """
                SELECT current_user = 'propintel_writer'
                    AND has_schema_privilege(current_user, 'app', 'USAGE')
                    AND NOT has_schema_privilege(current_user, 'analytics', 'USAGE')
                    AND (
                        SELECT bool_and(
                            has_table_privilege(current_user, relation, 'SELECT')
                            AND has_table_privilege(current_user, relation, 'INSERT')
                        )
                        FROM unnest(ARRAY[
                            'app.ai_budget', 'app.ai_reservations', 'app.ai_session_usage', 'app.ai_turns'
                        ]::regclass[]) AS tables(relation)
                    )
                """
            ).fetchone() == (True,)
    except psycopg.Error:
        return False


def reader_connection(dsn: str):
    """Open a read-only analytics connection (the propintel_reader role)."""
    if not dsn:
        raise ConnectionError("Reader database is not configured")
    return psycopg.connect(dsn, connect_timeout=CONNECT_TIMEOUT, options="-c statement_timeout=5000")
