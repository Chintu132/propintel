"""Compare Gold property_month with the PostgreSQL view the app uses, value by value.

    python -m lakehouse.reconcile --out warehouse        needs PROPINTEL_READER_DSN

Counts must be equal and money must be equal to the cent.
"""
import argparse
from decimal import ROUND_HALF_UP, Decimal
import os
import sys

import psycopg

from lakehouse.gold import ADDITIVE, AMOUNTS


def from_postgres(dsn):
    with psycopg.connect(dsn, connect_timeout=10) as conn:
        rows = conn.execute(f"SELECT property_id, month_end, {', '.join(ADDITIVE)} FROM analytics.property_month")
        return {(r[0], r[1]): dict(zip(ADDITIVE, r[2:])) for r in rows}


def from_gold(frame):
    return {(r.property_id, r.month_end): {c: r[c] for c in ADDITIVE} for r in frame.collect()}


def differences(expected, actual):
    """[(community, month, column, Postgres value, Gold value)]; a missing or extra row is one difference."""
    found = [(*key, "row", "present" if key in expected else None, "present" if key in actual else None)
             for key in sorted(set(expected) ^ set(actual))]
    cent = lambda v: Decimal(v).quantize(Decimal("0.01"), ROUND_HALF_UP)
    for key in sorted(set(expected) & set(actual)):
        for column in ADDITIVE:
            a, b = expected[key][column], actual[key][column]
            if (cent(a) != cent(b)) if column in AMOUNTS else (int(a) != int(b)):
                found.append((*key, column, a, b))
    return found


def main(argv=None):
    from lakehouse.pipeline import local_spark
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="warehouse")
    args = parser.parse_args(argv)
    expected = from_postgres(os.environ["PROPINTEL_READER_DSN"])
    actual = from_gold(local_spark().read.format("delta").load(f"{args.out}/gold/property_month"))
    found = differences(expected, actual)
    print(f"{len(expected)} Postgres rows, {len(actual)} Gold rows, {len(ADDITIVE)} columns, "
          f"{len(expected) * len(ADDITIVE)} values compared, {len(found)} differences")
    for item in found[:20]:
        print("  ", *item)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
