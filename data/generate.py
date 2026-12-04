
"""Fixed synthetic portfolio with explicit operational events."""
from datetime import date, timedelta

START = date(2026, 1, 1)
END = date(2026, 6, 30)
REGIONS = ("harbor", "inland", "foothills")
NAMES = ("Alder", "Birch", "Cedar", "Dogwood", "Elm", "Fir", "Grove", "Hazel")
TABLES = (
    "dim_property", "dim_unit", "dim_lease", "property_snapshot", "fact_unit_status_daily",
    "receivable_charge", "receivable_application", "fact_lease_expiry", "fact_make_ready",
)


def days(first, last):
    return (first + timedelta(days=offset) for offset in range((last - first).days + 1))


def generate():
    tables = {name: [] for name in TABLES}
    for index in range(24):
        region = REGIONS[index // 8]
        prop = f"demo-{index + 1:02}"
        name = f"{NAMES[index % 8]} at {region.title()} Commons"
        tables["dim_property"].append((prop, name, region))
        tables["property_snapshot"].extend((prop, day) for day in days(START, END))

        for number in range(1, 13 + index % 4):
            unit = f"{prop}-{number:02}"
            tables["dim_unit"].append((unit, prop, str(100 + number)))
            vacancy = START + timedelta(days=18 + (index * 11 + number * 19) % 156)
            turnover = number in (2, 5, 9, 11)
            ready = vacancy + timedelta(days=8 + (number + index) % 9)
            offline = number == 1
            for day in days(START, END):
                vacant = turnover and vacancy <= day < ready
                status = "nonrentable" if offline else "vacant" if vacant else "occupied"
                tables["fact_unit_status_daily"].append(
                    (unit, prop, day, status, vacancy if vacant else None)
                )
            if offline:
                continue

            lease = f"{unit}-a"
            move_in = date(2025, 7 + (number + index) % 5, 1)
            expires = vacancy if turnover else date(2026, 7 + index % 3, 1 + number)
            tables["dim_lease"].append((lease, unit, move_in, expires))
            if turnover:
                tables["fact_lease_expiry"].append((lease, "pending", None))
                tables["fact_make_ready"].append((f"{unit}-paint", unit, vacancy, vacancy, ready - timedelta(days=1)))
                if number == 5:
                    tables["fact_make_ready"].append(
                        (f"{unit}-repair", unit, vacancy, vacancy + timedelta(days=2), ready)
                    )
                next_lease = f"{unit}-b"
                tables["dim_lease"].append((next_lease, unit, ready, ready + timedelta(days=365)))
                tables["fact_lease_expiry"].append((next_lease, "pending", None))
            else:
                decision = ("renewed", "pending", "cancelled", "renewed")[(index + number) % 4]
                decided = None if decision == "pending" else expires - timedelta(days=25)
                tables["fact_lease_expiry"].append((lease, decision, decided))

            for month in range(1, 7):
                due = date(2026, month, 1)
                if turnover and vacancy <= due < ready:
                    continue
                active = f"{unit}-b" if turnover and due >= ready else lease
                charge = f"{unit}-{month:02}"
                rent = 105_000 + index * 1800 + number * 900
                tables["receivable_charge"].append((charge, active, due - timedelta(days=2), due, rent))
                payment_pattern = (month + index + number) % 12
                if payment_pattern < 9:
                    tables["receivable_application"].append((f"{charge}-p1", charge, due, "payment", rent))
                elif payment_pattern < 11:
                    tables["receivable_application"].extend((
                        (f"{charge}-p1", charge, due + timedelta(days=2), "payment", rent // 2),
                        (f"{charge}-p2", charge, due + timedelta(days=10), "payment", rent // 4),
                        (f"{charge}-c1", charge, due + timedelta(days=8), "credit", 2500),
                    ))
    return tables
