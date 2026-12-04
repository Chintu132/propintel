from dataclasses import dataclass, field
from os import getenv


@dataclass(frozen=True)
class Settings:
    reader_dsn: str = field(default="", repr=False)
    writer_dsn: str = field(default="", repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            reader_dsn=getenv("PROPINTEL_READER_DSN", ""),
            writer_dsn=getenv("PROPINTEL_WRITER_DSN", ""),
        )
