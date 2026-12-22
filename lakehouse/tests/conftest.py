import os
from pathlib import Path
import subprocess
import sys

import pytest

from data.generate import generate
from lakehouse.feeds import Feeds

SLICE = ("sandpiper-cove", "cypress-point", "red-clay-village")  # one small community per property system
os.environ.setdefault("LAKEHOUSE_TOKEN_KEY", "test-only-token-key")
os.environ.setdefault("LAKEHOUSE_VAULT_KEY", "test-only-vault-key")


@pytest.fixture(scope="session")
def tables():
    return generate()


@pytest.fixture(scope="session")
def full(tmp_path_factory, tables):
    """All 24 communities, loaded once by the command line tool, with everything it printed kept for the log scan."""
    base = tmp_path_factory.mktemp("full")
    manifest = Feeds(base / "landing", tables).export()
    done = subprocess.run([sys.executable, "-m", "lakehouse.pipeline", "--landing", base / "landing", "--out",
                           base / "warehouse"], cwd=Path(__file__).resolve().parents[2], text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    first = [line for line in done.stdout.splitlines() if "Error" in line or "Exception" in line][:10]
    assert done.returncode == 0, "\n".join(first) + "\n...\n" + done.stdout[-1500:]
    return {"landing": base / "landing", "out": base / "warehouse", "manifest": manifest, "log": done.stdout}


@pytest.fixture(scope="session")
def small(tmp_path_factory, tables):
    base = tmp_path_factory.mktemp("small")
    manifest = Feeds(base / "landing", tables, only=SLICE).export()
    return {"landing": base / "landing", "base": base, "manifest": manifest}


@pytest.fixture(scope="session")
def spark():
    from lakehouse.pipeline import local_spark
    session = local_spark()
    yield session
    session.stop()


@pytest.fixture(scope="session")
def house(spark, full):
    from lakehouse.pipeline import Lakehouse
    from lakehouse.privacy import Keys
    return Lakehouse(spark, full["out"], Keys.from_env())


@pytest.fixture(scope="session")
def ordered(spark, small):
    """The small slice, loaded in one go."""
    from lakehouse.pipeline import Lakehouse
    from lakehouse.privacy import Keys
    lake = Lakehouse(spark, small["base"] / "ordered", Keys.from_env())
    lake.run(small["landing"])
    return lake


def digest(house):
    """A fingerprint of every Gold table: row count and an order-free hash of all values."""
    out = {}
    for path in sorted(Path(house.path("gold")).iterdir()):
        frame = house.read(f"gold/{path.name}")
        row = frame.selectExpr("count(*) AS n", "sum(CAST(xxhash64(*) AS DECIMAL(38,0))) AS h").first()
        out[path.name] = (row.n, str(row.h))
    return out
