"""Turn the synthetic portfolio into three invented property-system feeds and one CRM feed.

    python -m lakehouse.feeds --out landing

Every source name, field name and code here is made up for this demo. Each community belongs to exactly
one property system. Faults are planted with a fixed seed and listed in manifest.json, so the tests can
check that each one was caught.

    pms_alpha  a full CSV snapshot at each month end (18 nights, not every night, to keep the demo small)
    pms_beta   JSON change events: insert, update, delete, each with a sequence number
    pms_gamma  paged JSON: other status codes, other date format, money in cents
    crm        prospects and visits, linked to communities by a name someone typed
"""
import argparse
import csv
from datetime import date, datetime, time, timedelta
import io
import json
from pathlib import Path
import random
import shutil

from data.generate import HORIZON, MONTH_ENDS, generate

SEED = 7319
PMS = ("pms_alpha", "pms_beta", "pms_gamma")
NIGHT = time(23, 30)
NAMES = ("Avery", "Blake", "Casey", "Devon", "Emery", "Finley", "Harper", "Jordan", "Kendall", "Logan", "Morgan",
         "Parker", "Quinn", "Reese", "Rowan", "Sage")


def person(number):
    """An obviously fake resident: the surname says so, .invalid can't receive mail, and 000 isn't an area code."""
    return {"name": f"{NAMES[number % len(NAMES)]} Fakename{number:05d}",
            "email": f"fake.resident{number:05d}@example.invalid",
            "phone": f"000-555-{number:05d}"}


# ---------------------------------------------------------------- the portfolio as each system knows it on a day

class Portfolio:
    """The generator's rows as dictionaries, with each source's own ids, as they were known on a given day."""

    def __init__(self, tables, only=None):
        self.communities = tables["dim_property"]
        self.owner = {row[0]: PMS[i % 3] for i, row in enumerate(self.communities)}
        self.code = {}
        for i, row in enumerate(self.communities):
            self.code[row[0]] = {"pms_alpha": f"S{i // 3 + 1:02d}", "pms_beta": f"cx-{500 + i}",
                                 "pms_gamma": str(9000 + i)}[self.owner[row[0]]]
        if only:  # a small slice for quick tests; owners, codes and ids stay the same as in the full export
            self.owner = {slug: owner for slug, owner in self.owner.items() if slug in only}
        self.tables = tables
        self.resident = {}
        for row in tables["fact_lease"]:  # a renewal keeps the resident of the lease before it
            self.resident[row[0]] = self.resident.get(row[8], len(self.resident) + 1)

    def rows(self, source, day):
        """Everything `source` knows at the end of `day`: {entity: {key: record}}. Later facts are left out."""
        mine = {slug for slug, owner in self.owner.items() if owner == source}
        known = lambda d: d if d is not None and d <= day else None
        out = {name: {} for name in ("community", "unit", "lease", "unit_month", "ledger", "turn", "job")}
        for slug, name, region, grade, year, units, city in self.communities:
            if slug in mine:
                out["community"][slug] = dict(slug=slug, name=name, region=region, grade=grade, year=year,
                                              units=units, city=city)
        for unit, slug, number, kind, sqft, model in self.tables["dim_unit"]:
            if slug in mine:
                out["unit"][unit] = dict(unit=unit, slug=slug, number=number, kind=kind, sqft=sqft, model=model)
        for r in self.tables["fact_lease"]:
            if r[2] in mine and r[9] <= day:
                told = known(r[11])  # the move-out day is agreed when notice is given
                out["lease"][r[0]] = dict(
                    lease=r[0], unit=r[1], slug=r[2], start=r[3], end=r[4], rent=r[5], concession=r[6], kind=r[7],
                    previous=r[8], signed=r[9], move_in=r[10], notice=told, move_out=r[12] if told else None,
                    increase=r[13], term=r[14], resident=self.resident[r[0]])
        for unit, month, slug, status, market, rent in self.tables["fact_unit_month"]:
            if slug in mine and month == day:
                out["unit_month"][unit] = dict(unit=unit, month=month, slug=slug, status=status, market=market,
                                               rent=rent)
        for r in self.tables["fact_ledger_month"]:
            if r[2] in mine and r[1] == day:
                out["ledger"][r[0]] = dict(lease=r[0], month=r[1], slug=r[2], charged=r[3], collected=r[4],
                                           aged=r[5:9], former=r[9])
        for unit, slug, vacated, ready in self.tables["fact_make_ready"]:
            if slug in mine and vacated <= day:
                out["turn"][(unit, vacated)] = dict(unit=unit, slug=slug, vacated=vacated, ready=known(ready))
        for job, slug, trade, opened, done in self.tables["fact_work_order"]:
            if slug in mine and opened <= day:
                out["job"][job] = dict(job=job, slug=slug, trade=trade, opened=opened, done=known(done))
        return out


# ---------------------------------------------------------------- pms_alpha: CSV snapshots

ALPHA_KIND = {"studio": "0 bed", "1BR": "1 bed", "2BR": "2 bed", "3BR": "3 bed"}
ALPHA_STATE = {"occupied": "LIVED", "occupied_notice": "LEAVING", "occupied_notice_leased": "LEAVING-TAKEN",
               "vacant_leased": "EMPTY-TAKEN", "vacant_ready": "EMPTY-CLEAN", "vacant_not_ready": "EMPTY-DIRTY",
               "down": "OFFLINE", "model": "SHOW"}


def us(day):
    return day.strftime("%m/%d/%Y") if day else ""


def cash(value):
    return "" if value is None else f"{value:,.2f}"


def alpha_rows(entity, r, code):
    site = code.get(r["slug"], r["slug"])
    if entity == "community":
        return "sites", dict(site_code=site, site_name=r["name"], area=r["region"], grade=r["grade"], built=r["year"],
                             door_count=r["units"], town=r["city"])
    if entity == "unit":
        return "doors", dict(door_ref=f"D{r['unit']}", site_code=site, door_label=r["number"],
                             layout=ALPHA_KIND[r["kind"]], floor_sqft=r["sqft"], show_home="Y" if r["model"] else "N")
    if entity == "lease":
        who = person(r["resident"])
        return "agreements", dict(
            agreement_ref=f"AG{r['lease']}", door_ref=f"D{r['unit']}", site_code=site, begins=us(r["start"]),
            finishes=us(r["end"]), rent_amount=cash(r["rent"]), giveaway_amount=cash(r["concession"]),
            kind="N" if r["kind"] == "new" else "R", follows_ref=f"AG{r['previous']}" if r["previous"] else "",
            signed=us(r["signed"]), moved_in=us(r["move_in"]), notice=us(r["notice"]), moved_out=us(r["move_out"]),
            uplift_pct="" if r["increase"] is None else r["increase"], months=r["term"], holder_name=who["name"],
            holder_email=who["email"], holder_phone=who["phone"])
    if entity == "unit_month":
        return "door_nights", dict(door_ref=f"D{r['unit']}", site_code=site, night=us(r["month"]),
                                   state=ALPHA_STATE[r["status"]], asking_rent=cash(r["market"]),
                                   paying_rent=cash(r["rent"]))
    if entity == "ledger":
        return "balances", dict(agreement_ref=f"AG{r['lease']}", site_code=site, night=us(r["month"]),
                                billed=cash(r["charged"]), received=cash(r["collected"]), due_30=cash(r["aged"][0]),
                                due_60=cash(r["aged"][1]), due_90=cash(r["aged"][2]), due_older=cash(r["aged"][3]),
                                left_home="Y" if r["former"] else "N")
    if entity == "turn":
        return "turns", dict(door_ref=f"D{r['unit']}", site_code=site, emptied=us(r["vacated"]),
                             finished=us(r["ready"]))
    return "jobs", dict(job_ref=f"J{r['job']}", site_code=site, trade=r["trade"].upper(), opened=us(r["opened"]),
                        closed=us(r["done"]))


# ---------------------------------------------------------------- pms_beta: change events

def iso(day):
    return day.isoformat() if day else None


def beta_rows(entity, r, code):
    home = code.get(r["slug"], r["slug"])
    if entity == "community":
        return "complex", home, dict(complex_id=home, title=r["name"], region_key=r["region"], tier=r["grade"],
                                     opened_year=r["year"], homes=r["units"], city=r["city"])
    if entity == "unit":
        return "apartment", f"apt-{r['unit']}", dict(
            apartment_id=f"apt-{r['unit']}", complex_id=home, door=r["number"], plan=r["kind"].lower(),
            area_sqft=r["sqft"], showcase=r["model"])
    if entity == "lease":
        who = person(r["resident"])
        return "contract", f"c-{r['lease']}", dict(
            contract_id=f"c-{r['lease']}", apartment_id=f"apt-{r['unit']}", complex_id=home, from_date=iso(r["start"]),
            to_date=iso(r["end"]), monthly=float(r["rent"]), credit_total=float(r["concession"]), type=r["kind"],
            renews=f"c-{r['previous']}" if r["previous"] else None, signed_date=iso(r["signed"]),
            arrival=iso(r["move_in"]), notice_date=iso(r["notice"]), departure=iso(r["move_out"]),
            change_pct=r["increase"], length_months=r["term"],
            occupant={"full_name": who["name"], "mail": who["email"], "mobile": who["phone"]})
    if entity == "unit_month":
        return "apartment_month", f"apt-{r['unit']}/{iso(r['month'])}", dict(
            apartment_id=f"apt-{r['unit']}", complex_id=home, month_end=iso(r["month"]), occupancy=r["status"],
            list_rent=float(r["market"]), contract_rent=None if r["rent"] is None else float(r["rent"]))
    if entity == "ledger":
        return "account_month", f"c-{r['lease']}/{iso(r['month'])}", dict(
            contract_id=f"c-{r['lease']}", complex_id=home, month_end=iso(r["month"]), invoiced=r["charged"],
            paid=r["collected"], aged_a=r["aged"][0], aged_b=r["aged"][1], aged_c=r["aged"][2], aged_d=r["aged"][3],
            departed=r["former"])
    if entity == "turn":
        return "turnover", f"apt-{r['unit']}/{iso(r['vacated'])}", dict(
            apartment_id=f"apt-{r['unit']}", complex_id=home, empty_since=iso(r["vacated"]), usable_from=iso(r["ready"]))
    return "ticket", f"t-{r['job']}", dict(ticket_id=f"t-{r['job']}", complex_id=home, team=r["trade"],
                                           raised=iso(r["opened"]), solved=iso(r["done"]))


def happened(entity, r, new, day):
    """The day a change took place, so pms_beta events carry real dates and not only the batch date."""
    first = date(2025, 1, 1)
    when = {"lease": r.get("signed") if new else r.get("notice"), "turn": r.get("vacated") if new else r.get("ready"),
            "job": r.get("opened") if new else r.get("done"), "community": first, "unit": first}.get(entity, day)
    return min(max(when or day, first), day)


# ---------------------------------------------------------------- pms_gamma: paged JSON

GAMMA_STATE = {"occupied": 10, "occupied_notice": 11, "occupied_notice_leased": 12, "vacant_leased": 20,
               "vacant_ready": 21, "vacant_not_ready": 22, "down": 30, "model": 40}
GAMMA_KIND = {"studio": "ST", "1BR": "B1", "2BR": "B2", "3BR": "B3"}
PAGE = 1000


def dmy(day):
    return day.strftime("%d %b %Y") if day else None


def cents(value):
    return None if value is None else round(value * 100)


def gamma_rows(entity, r, code):
    place = code.get(r["slug"], r["slug"])
    if entity == "community":
        return "places", dict(id=place, label=r["name"], zone=r["region"], band=r["grade"], year=r["year"],
                              size=r["units"], locality=r["city"])
    if entity == "unit":
        return "spaces", dict(id=str(70000 + r["unit"]), place=place, tag=r["number"], shape=GAMMA_KIND[r["kind"]],
                              sqft=r["sqft"], demo=int(r["model"]))
    if entity == "lease":
        who = person(r["resident"])
        return "tenancies", dict(
            id=str(r["lease"]), space=str(70000 + r["unit"]), place=place, start=dmy(r["start"]), stop=dmy(r["end"]),
            rent_cents=cents(r["rent"]), incentive_cents=cents(r["concession"]), origin=1 if r["kind"] == "new" else 2,
            prior=str(r["previous"]) if r["previous"] else None, signed=dmy(r["signed"]), entered=dmy(r["move_in"]),
            notice=dmy(r["notice"]), exited=dmy(r["move_out"]), rise_pct=r["increase"], term=r["term"],
            contact=who["name"], contact_email=who["email"], contact_phone=who["phone"])
    if entity == "unit_month":
        return "space_periods", dict(space=str(70000 + r["unit"]), place=place, period=dmy(r["month"]),
                                     status=GAMMA_STATE[r["status"]], market_cents=cents(r["market"]),
                                     rent_cents=cents(r["rent"]))
    if entity == "ledger":
        return "tenancy_periods", dict(
            tenancy=str(r["lease"]), place=place, period=dmy(r["month"]), charge_cents=cents(r["charged"]),
            paid_cents=cents(r["collected"]), owed1_cents=cents(r["aged"][0]), owed2_cents=cents(r["aged"][1]),
            owed3_cents=cents(r["aged"][2]), owed4_cents=cents(r["aged"][3]), moved_on=int(r["former"]))
    if entity == "turn":
        return "resets", dict(space=str(70000 + r["unit"]), place=place, since=dmy(r["vacated"]), done=dmy(r["ready"]))
    return "requests", dict(id=str(r["job"]), place=place, skill=r["trade"][:4].upper(), opened=dmy(r["opened"]),
                            closed=dmy(r["done"]))


# ---------------------------------------------------------------- writing files, with the planted faults

class Feeds:
    def __init__(self, out, tables=None, only=None):
        self.out = Path(out)
        self.book = Portfolio(tables or generate(), only)
        self.rng = random.Random(SEED)
        self.faults = []
        self.next_person = max(self.book.resident.values()) + 1

    def fault(self, kind, source, expect, **detail):
        self.faults.append({"id": f"f{len(self.faults) + 1:03d}", "kind": kind, "source": source, "expect": expect,
                            **detail})

    def write(self, source, folder, name, text):
        path = self.out / source / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def ghost(self, source, day, number):
        """A lease typed in by mistake and removed later. It must never reach Gold."""
        slug = min(s for s, owner in self.book.owner.items() if owner == source)
        unit = next(u for u in self.book.tables["dim_unit"] if u[1] == slug)[0]
        self.next_person += 1
        return dict(lease=990000 + number, unit=unit, slug=slug, start=day, end=day + timedelta(days=364), rent=1234,
                    concession=0, kind="new", previous=None, signed=day, move_in=day, notice=None, move_out=None,
                    increase=None, term=12, resident=self.next_person)

    # ---- pms_alpha
    def alpha(self):
        src, ghosts = "pms_alpha", [self.ghost("pms_alpha", date(2025, 4, 30), n) for n in range(3)]

        def save(folder, name, rows, stamp):
            text = io.StringIO()
            rows = [{"exported_at": stamp.isoformat(sep=" "), **row} for row in rows]
            writer = csv.DictWriter(text, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
            return self.write(src, folder, f"{name}.csv", text.getvalue())

        for day in MONTH_ENDS:
            files = {}
            for entity, records in self.book.rows(src, day).items():
                for record in records.values():
                    name, row = alpha_rows(entity, record, self.book.code)
                    files.setdefault(name, []).append(row)
            stamp, folder = datetime.combine(day, NIGHT), day.isoformat()
            if day in (date(2025, 4, 30), date(2025, 5, 31)):
                files["agreements"] += [alpha_rows("lease", g, self.book.code)[1] for g in ghosts]
            if day >= date(2025, 7, 31):  # a new column turns up mid-year
                for n, row in enumerate(files["agreements"]):
                    row["paperless"] = "Y" if n % 3 else "N"
            if day == date(2025, 6, 30):  # corrected by the next snapshot
                for row in self.rng.sample(files["agreements"], 3):
                    self.fault("bad_type", src, "quarantined", entity="lease", key=row["agreement_ref"],
                               reason="bad_value:monthly_rent")
                    row["rent_amount"] = "TBC"
            if day == date(2025, 10, 31):
                for n in range(4):
                    row = dict(files["door_nights"][n], door_ref=f"D99990{n}")
                    files["door_nights"].append(row)
                    self.fault("orphan_key", src, "orphan", entity="unit_month",
                               key=f"{row['door_ref']}|{row['night']}", reason="orphan_key:unit")
            if day == date(2025, 11, 30):  # the same night is exported again the next morning, corrected
                good = [dict(row) for row in files["door_nights"]]
                for row in self.rng.sample(files["door_nights"], 4):
                    self.fault("bad_type", src, "quarantined", entity="unit_month",
                               key=f"{row['door_ref']}|{row['night']}", reason="bad_value:market_rent")
                    row["asking_rent"] = "#REF!"
                save(f"{folder}-corrected", "door_nights", good, stamp + timedelta(hours=9))
            for name, rows in files.items():
                path = save(folder, name, rows, stamp)
                if (day, name) in ((date(2025, 8, 31), "agreements"), (date(2026, 1, 31), "balances")):
                    copy = self.write(src, f"{folder}-resent", path.name, path.read_text(encoding="utf-8"))
                    self.fault("duplicate_file", src, "file_skipped", file=copy.relative_to(self.out).as_posix(),
                                   original=path.relative_to(self.out).as_posix())
        self.fault("new_column", src, "drift_logged", entity="agreements", column="paperless")
        for g in ghosts:
            self.fault("removed_record", src, "deleted", entity="lease", key=f"AG{g['lease']}")

    # ---- pms_beta
    def beta(self):
        src, code, before, seq = "pms_beta", self.book.code, {}, 1000
        batches = []
        ghosts = [self.ghost(src, date(2025, 3, 10), n + 10) for n in range(3)]
        for day in MONTH_ENDS:
            events, seen = [], {}
            for entity, records in self.book.rows(src, day).items():
                for record in records.values():
                    table, key, row = beta_rows(entity, record, code)
                    seen[(table, key)] = row
                    old = before.get((table, key))
                    if old != row:
                        events.append((happened(entity, record, old is None, day),
                                       "insert" if old is None else "update", table, key, row))
            if day == date(2025, 3, 31):
                for g in ghosts:
                    table, key, row = beta_rows("lease", g, code)
                    events.append((date(2025, 3, 10), "insert", table, key, row))
                    events.append((date(2025, 3, 11), "update", table, key, dict(row, monthly=1300.0)))
            if day == date(2025, 5, 31):
                for g in ghosts:
                    table, key, row = beta_rows("lease", g, code)
                    events.append((date(2025, 5, 5), "delete", table, key, {"contract_id": key}))
                    self.fault("removed_record", src, "deleted", entity="lease", key=key)
            before.update(seen)
            events.sort(key=lambda e: (e[0], e[2], e[3], e[1] != "insert"))
            batch = []
            for when, op, table, key, row in events:
                seq += 1
                batch.append({"seq": seq, "op": op, "table": table, "at": f"{when}T12:00:00Z", "row": row})
            if day == date(2025, 9, 30):  # a wrong value, then the correction with a later sequence number
                months = [e for e in batch if e["table"] == "apartment_month"]
                for event in self.rng.sample(months, 5):
                    seq += 1
                    batch.append(dict(event, seq=seq, op="update"))
                    event["row"] = dict(event["row"], list_rent="n/a")
                    self.fault("bad_type", src, "quarantined", entity="unit_month",
                               key=f"{event['row']['apartment_id']}|{event['row']['month_end']}",
                               reason="bad_value:market_rent")
            if day == date(2025, 12, 31):
                for n, event in enumerate([e for e in batch if e["table"] == "account_month"][:5]):
                    seq += 1
                    batch.append(dict(event, seq=seq, row=dict(event["row"], contract_id=f"c-88880{n}")))
                    self.fault("orphan_key", src, "orphan", entity="ledger_month", key=f"c-88880{n}|{day}",
                               reason="orphan_key:lease")
            batches.append(batch)
        self._late_events(batches)
        for day, batch in zip(MONTH_ENDS, batches):
            if day.month % 2:  # events inside a file are not in order either
                self.rng.shuffle(batch)
            self.write(src, day.isoformat(), "events.jsonl", "".join(json.dumps(e) + "\n" for e in batch))
        replay = batches[8]
        self.write(src, "2025-11-15-replay", "events.jsonl",
                   "".join(json.dumps({**e, "replayed": True}) + "\n" for e in replay))
        self.fault("replayed_batch", src, "duplicates", file="pms_beta/2025-11-15-replay/events.jsonl",
                   records=len(replay))

    def _late_events(self, batches):
        """Move first versions into the file after their own update, so the old version arrives last."""
        position = {}
        for i, batch in enumerate(batches):
            for event in batch:
                key = event["row"].get("contract_id")
                if event["table"] == "contract" and event["op"] in ("insert", "update"):
                    position.setdefault(key, []).append((i, event))
        pairs = [(k, v) for k, v in position.items() if len(v) == 2 and v[0][0] < v[1][0] < len(batches) - 1
                 and not k.startswith("c-99")]
        for key, ((i, first), (j, _)) in self.rng.sample(pairs, 12):
            batches[i].remove(first)
            batches[j + 1].append(first)
            self.fault("late_event", "pms_beta", "superseded", entity="lease", key=key, seq=first["seq"])
        # An update to a deleted lease that shows up after the delete must not bring it back.
        ghost = next(e for e in batches[2] if e["op"] == "update" and e["row"].get("contract_id", "").startswith("c-99"))
        batches[2].remove(ghost)
        batches[6].append(ghost)
        self.fault("late_event", "pms_beta", "superseded", entity="lease", key=ghost["row"]["contract_id"],
                   seq=ghost["seq"])

    # ---- pms_gamma
    def gamma(self):
        src, code, before, revs = "pms_gamma", self.book.code, {}, {}
        ghosts = [self.ghost(src, date(2025, 6, 30), n + 20) for n in range(2)]
        redo = []
        for day in MONTH_ENDS:
            items = {}

            def add(endpoint, key, row, **extra):
                revs[(endpoint, key)] = revs.get((endpoint, key), 0) + 1
                item = {**row, "rev": revs[(endpoint, key)], "changed": datetime.combine(day, NIGHT).isoformat(), **extra}
                items.setdefault(endpoint, []).append(item)
                return item

            for endpoint, key, row in redo:  # yesterday's bad values, corrected at the source
                add(endpoint, key, row)
            redo = []
            for entity, records in self.book.rows(src, day).items():
                for key, record in records.items():
                    endpoint, row = gamma_rows(entity, record, code)
                    key = (key, day) if entity in ("unit_month", "ledger") else key
                    if before.get((endpoint, key)) != row:
                        before[(endpoint, key)] = row
                        item = add(endpoint, key, row)
                        if endpoint == "tenancies" and day >= date(2025, 10, 31):
                            item["autopay"] = record["lease"] % 2
            if day in (date(2025, 6, 30), date(2025, 8, 31)):
                for g in ghosts:
                    endpoint, row = gamma_rows("lease", g, code)
                    if day.month == 6:
                        add(endpoint, g["lease"], row)
                    else:
                        add(endpoint, g["lease"], {"id": row["id"]}, removed=True)
                        self.fault("removed_record", src, "deleted", entity="lease", key=row["id"])
            if day == date(2025, 7, 31):
                for item in self.rng.sample(items["requests"], 3):
                    redo.append(("requests", int(item["id"]), before[("requests", int(item["id"]))]))
                    item["opened"] = "31 Feb 2025"
                    self.fault("bad_type", src, "quarantined", entity="work_order", key=item["id"],
                               reason="bad_value:opened_on")
            if day == date(2026, 2, 28):
                for item in self.rng.sample(items["space_periods"], 3):
                    redo.append(("space_periods", (int(item["space"]) - 70000, day),
                                 before[("space_periods", (int(item["space"]) - 70000, day))]))
                    item["status"] = 77
                    self.fault("unknown_code", src, "quarantined", entity="unit_month",
                               key=f"{item['space']}|{item['period']}", reason="unknown_code:status")
            if day == date(2025, 9, 30):
                for n in range(3):
                    row = dict(items["requests"][n], id=f"77770{n}", place="9999")
                    items["requests"].append(row)
                    self.fault("orphan_key", src, "orphan", entity="work_order", key=row["id"],
                               reason="orphan_key:property")
            if day == date(2026, 3, 31):  # someone typed a phone number and an email into a free field
                for item, note in zip(items["tenancies"][:2], ("call 000-555-01234 after 5", "mail fake.resident00077@example.invalid")):
                    item["remark"] = note
                    self.fault("contact_in_free_text", src, "masked", entity="tenancies", key=item["id"], column="remark")
            for endpoint, rows in items.items():
                pages = [rows[i:i + PAGE] for i in range(0, len(rows), PAGE)]
                for n, page in enumerate(pages, 1):
                    path = self.write(src, f"{day.isoformat()}/{endpoint}", f"page-{n:03d}.json", json.dumps(
                        {"endpoint": endpoint, "page": n, "pages": len(pages), "items": page}))
                    if (day, endpoint, n) == (date(2025, 12, 31), "space_periods", 1):
                        copy = self.write(src, f"{day.isoformat()}-retry/{endpoint}", path.name,
                                          path.read_text(encoding="utf-8"))
                        self.fault("duplicate_file", src, "file_skipped", file=copy.relative_to(self.out).as_posix(),
                                   original=path.relative_to(self.out).as_posix())
        self.fault("new_column", src, "drift_logged", entity="tenancies", column="autopay")

    # ---- crm
    def crm(self):
        src, rng = "crm", self.rng
        names = {row[0]: row[1] for row in self.book.communities}
        signed = [r for r in self.book.tables["fact_lease"] if r[7] == "new" and r[9] >= MONTH_ENDS[0].replace(day=1)
                  and r[2] in self.book.owner]
        prospects, visits = {}, {}
        number = 0

        def typed(slug):
            """The community name as a person might type it."""
            name = names[slug]
            roll = rng.random()
            if roll < 0.70:
                return name
            if roll < 0.80:
                return name.upper() if roll < 0.75 else f" {name.lower()} "
            if roll < 0.88:
                return f"{name} Apts"
            if roll < 0.94 and name.startswith("The "):
                return name[4:]
            at = rng.randrange(2, len(name) - 2)
            return name[:at] + name[at + 1:]  # one letter missing

        def lead(slug, who, created, status):
            nonlocal number
            number += 1
            ref = f"P{number:05d}"
            text = typed(slug)
            prospects.setdefault(created.replace(day=1), []).append(
                dict(prospect_ref=ref, community=text, full_name=who["name"], email=who["email"].upper(),
                     phone=who["phone"], channel=rng.choice(["web", "walk-in", "referral", "listing"]),
                     created=iso(created), stage=status, saved_at=f"{created} 18:00:00"))
            self.links[text] = slug
            if rng.random() < (0.9 if status == "signed" else 0.45):
                day = min(created + timedelta(days=rng.randint(0, 6)), HORIZON)
                visits.setdefault(day.replace(day=1), []).append(
                    dict(visit_ref=f"V{number:05d}", prospect_ref=ref, visited=iso(day),
                         result="toured" if rng.random() < 0.85 else "no-show", saved_at=f"{day} 19:00:00"))

        self.links = {}
        for r in signed:
            lead(r[2], person(self.book.resident[r[0]]), max(r[9] - timedelta(days=rng.randint(1, 20)),
                                                             MONTH_ENDS[0].replace(day=1)), "signed")
            if rng.random() < 0.8:
                self.next_person += 1
                lead(r[2], person(self.next_person), r[9], "lost")
        for n, text in enumerate(("Riverbend Towers", "Pointe", "Test Community", "Sunset")):
            self.next_person += 1
            who = person(self.next_person)
            ref = f"P9999{n}"
            prospects[date(2025, 8, 1)].append(
                dict(prospect_ref=ref, community=text, full_name=who["name"], email=who["email"], phone=who["phone"],
                     channel="web", created="2025-08-15", stage="open", saved_at="2025-08-15 18:00:00"))
            self.fault("unknown_community", src, "quarantined", entity="lead", key=ref, reason="unmatched_community")
        for name, months in (("prospects", prospects), ("visits", visits)):
            for month, rows in sorted(months.items()):
                text = io.StringIO()
                writer = csv.DictWriter(text, list(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
                self.write(src, month.strftime("%Y-%m"), f"{name}.csv", text.getvalue())

    def export(self):
        if self.out.exists():
            if self.out.is_dir() and any(self.out.iterdir()) and not (self.out / "manifest.json").exists():
                raise SystemExit(f"{self.out} has other files in it. Choose an empty folder.")
            shutil.rmtree(self.out)
        self.alpha()
        self.beta()
        self.gamma()
        self.crm()
        people = range(1, self.next_person + 1)
        manifest = {"note": "Every planted fault and what the pipeline must do with it.", "people": len(people),
                    "faults": self.faults, "community_names": self.links}
        (self.out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8", newline="\n")
        return manifest


def community_codes(source):
    """The community codes each source uses, for its mapping file."""
    book = Portfolio(generate())
    return {code: slug for slug, code in book.code.items() if book.owner[slug] == source}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="landing")
    manifest = Feeds(parser.parse_args().out).export()
    print(f"wrote the feeds with {len(manifest['faults'])} planted faults")


if __name__ == "__main__":
    main()
