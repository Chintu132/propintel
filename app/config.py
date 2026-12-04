from dataclasses import dataclass, field
from os import getenv

from psycopg.conninfo import conninfo_to_dict, make_conninfo


def dsn_from_env(name: str) -> str:
    """Read a connection string. If PROPINTEL_DB_NAME is set, connect to that database instead.

    This lets a new release run on its own database on the same server, with the same logins,
    while the previous release keeps its database untouched for rollback.
    """
    dsn = getenv(name, "")
    database = getenv("PROPINTEL_DB_NAME", "").strip()
    if not dsn or not database:
        return dsn
    return make_conninfo(**{**conninfo_to_dict(dsn), "dbname": database})


@dataclass(frozen=True)
class Settings:
    reader_dsn: str = field(default="", repr=False)
    writer_dsn: str = field(default="", repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            reader_dsn=dsn_from_env("PROPINTEL_READER_DSN"),
            writer_dsn=dsn_from_env("PROPINTEL_WRITER_DSN"),
        )
