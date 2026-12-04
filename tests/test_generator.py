from collections import Counter

from data import generate as gen


def test_generator_is_deterministic(tables):
    again = gen.generate()
    assert gen.fingerprint(again) == gen.fingerprint(tables)
    assert again["fact_lease"][:50] == tables["fact_lease"][:50]


def test_portfolio_shape(tables):
    props = tables["dim_property"]
    assert len(props) == 24
    assert {p[2] for p in props} == {"metro-north", "lakeshore", "southgate"}
    assert all(80 <= p[5] <= 420 for p in props)
    assert 5000 <= sum(p[5] for p in props) <= 6000
    assert {p[3] for p in props} == {"A", "B", "C"}
    assert all(1978 <= p[4] <= 2022 for p in props)
    assert len(tables["dim_month"]) == 18
    assert tables["dim_month"][0][0].isoformat() == "2025-01-31"
    assert tables["dim_month"][-1][0].isoformat() == "2026-06-30"


def test_units_match_property_sizes(tables):
    counts = Counter(u[1] for u in tables["dim_unit"])
    for prop in tables["dim_property"]:
        assert counts[prop[0]] == prop[5]
    models = Counter(u[1] for u in tables["dim_unit"] if u[5])
    assert set(models.values()) <= {1, 2} and len(models) == 24
    assert {u[3] for u in tables["dim_unit"]} == {"studio", "1BR", "2BR", "3BR"}


def test_market_rents_are_in_a_believable_band(tables):
    rents = [row[4] for row in tables["fact_unit_month"]]
    assert 880 <= min(rents) and max(rents) <= 2800
    latest = sorted(r[4] for r in tables["fact_unit_month"] if r[1] == gen.HORIZON)
    assert 1000 <= latest[len(latest) // 2] <= 2200  # median


def test_every_unit_has_a_status_every_month(tables):
    assert len(tables["fact_unit_month"]) == len(tables["dim_unit"]) * 18
    assert {r[3] for r in tables["fact_unit_month"]} == {
        "occupied", "occupied_notice", "occupied_notice_leased", "vacant_leased", "vacant_ready",
        "vacant_not_ready", "down", "model"}
    for row in tables["fact_unit_month"]:
        assert (row[5] is not None) == (row[3] in ("occupied", "occupied_notice", "occupied_notice_leased"))


def test_leases_are_consistent(tables):
    by_id = {row[0]: row for row in tables["fact_lease"]}
    for lease in tables["fact_lease"]:
        lid, _unit, _prop, start, end, rent, concession, kind, prev, signed, move_in, notice, move_out, inc, term = lease
        assert end > start and term in (6, 9, 12, 15)
        assert 0 <= concession <= rent
        assert signed <= start
        if kind == "renewal":
            before = by_id[prev]
            assert start == before[4] + __import__("datetime").timedelta(days=1)
            assert move_in is None and inc is not None
        else:
            assert prev is None and move_in == start
        if notice is not None:
            assert notice <= gen.HORIZON  # nothing is known after the last month
            assert move_out == end
        if move_out is not None:
            assert notice is not None
    kinds = Counter(row[7] for row in tables["fact_lease"])
    assert kinds["renewal"] > 2000 and kinds["new"] > 4000


def test_ledger_rows_are_sane(tables):
    for row in tables["fact_ledger_month"]:
        charged, collected, *buckets = row[3:]
        assert 0 <= collected <= charged + 0.01
        assert all(b >= 0 for b in buckets)
    assert any(row[8] > 0 for row in tables["fact_ledger_month"])  # some 90+ balances exist


def test_make_ready_and_work_orders(tables):
    for _unit, _prop, vacated, ready in tables["fact_make_ready"]:
        assert ready is None or ready > vacated
    cats = {row[2] for row in tables["fact_work_order"]}
    assert "make_ready" in cats and {"plumbing", "hvac"} <= cats
    assert all(row[4] is None or row[4] >= row[3] for row in tables["fact_work_order"])
