"""Deploy the lakehouse to a Databricks workspace, run it, and save what came out.

    python scripts/databricks_run.py --host https://<workspace>.cloud.databricks.com --out databricks-out
    python scripts/databricks_run.py --compare --out databricks-out      needs PROPINTEL_READER_DSN

It needs the Databricks CLI, and uses the generated demo data only. The first run opens a browser to sign in.
It can be run again at any time. --compare checks the saved Gold table against PostgreSQL, value by value.
"""
import argparse
import configparser
from datetime import date
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PROFILE = "propintel"
SPACE = "workspace.propintel"
LANDING = "/Volumes/workspace/propintel/landing"


class Failed(Exception):
    pass


class Run:
    def __init__(self, out):
        self.out = Path(out).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.log = (self.out / "log.txt").open("w", encoding="utf-8")
        self.warehouse = None

    def say(self, text):
        print(text, flush=True)
        self.note(text)

    def note(self, text):
        self.log.write(text + "\n")
        self.log.flush()

    def cli(self, *args, cwd=ROOT, check=True, quiet=False):
        """One CLI command. Its output goes to the log unless it could hold something private."""
        done = subprocess.run(["databricks", *args, "-p", PROFILE], cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        self.note(f"$ databricks {' '.join(args)}  -> {done.returncode}")
        if not quiet:
            self.note(done.stdout[-20000:] + done.stderr[-20000:])
        if check and done.returncode:
            raise Failed(f"databricks {' '.join(args[:2])} failed: {(done.stderr or done.stdout).strip()[-1500:]}")
        return done

    def api(self, method, path, body=None, quiet=False):
        if body is None:
            return json.loads(self.cli("api", method, path, quiet=quiet).stdout or "{}")
        # A file, because quotes in an argument do not survive every shell and secrets should not be in one.
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "body.json"
            file.write_text(json.dumps(body), encoding="utf-8")
            done = self.cli("api", method, path, "--json", f"@{file}", quiet=quiet)
        return json.loads(done.stdout or "{}")

    def sql(self, statement):
        """Rows of one statement as dictionaries of text."""
        self.note(f"SQL {statement}")
        reply = self.api("post", "/api/2.0/sql/statements", {
            "warehouse_id": self.warehouse, "statement": statement, "wait_timeout": "50s"}, quiet=True)
        while reply["status"]["state"] in ("PENDING", "RUNNING"):
            time.sleep(3)
            reply = self.api("get", f"/api/2.0/sql/statements/{reply['statement_id']}", quiet=True)
        if reply["status"]["state"] != "SUCCEEDED":
            raise Failed(f"SQL failed: {json.dumps(reply['status'])[:1500]}\n  {statement}")
        names = [c["name"] for c in reply.get("manifest", {}).get("schema", {}).get("columns", [])]
        part, rows = reply.get("result", {}), []
        while part:
            rows += part.get("data_array") or []
            link = part.get("next_chunk_internal_link")
            part = self.api("get", link, quiet=True) if link else None
        return [dict(zip(names, row)) for row in rows]


def saved_host():
    """The workspace that the saved profile points at, or None when there is no profile yet."""
    config = configparser.ConfigParser(default_section="no default", interpolation=None)
    config.read(os.getenv("DATABRICKS_CONFIG_FILE") or Path.home() / ".databrickscfg", encoding="utf-8")
    return config.get(PROFILE, "host", fallback=None)


def sign_in(run, host):
    plain = lambda url: url.lower().split("://")[-1].split("/")[0]
    if saved_host() and plain(saved_host()) != plain(host):
        raise Failed(f"The saved profile '{PROFILE}' is for {saved_host()}, not {host}. Nothing was changed.")
    if run.cli("current-user", "me", check=False, quiet=True).returncode:
        run.say("Opening your browser to sign in to Databricks ...")
        # Not captured: this one talks to the person.
        if subprocess.run(["databricks", "auth", "login", "--host", host, "-p", PROFILE],
                          env={**os.environ, "DATABRICKS_AITOOLS_AUTO_INSTALL": "false"}).returncode:
            raise Failed("Sign-in did not finish.")
        run.cli("current-user", "me", quiet=True)
    warehouses = run.api("get", "/api/2.0/sql/warehouses").get("warehouses", [])
    if not warehouses:
        raise Failed("This workspace has no SQL warehouse.")
    run.warehouse = warehouses[0]["id"]


def load_landing(run):
    from lakehouse.feeds import PMS
    run.sql("CREATE SCHEMA IF NOT EXISTS " + SPACE)
    run.sql(f"CREATE VOLUME IF NOT EXISTS {SPACE}.landing")
    there = run.cli("fs", "ls", f"dbfs:{LANDING}", check=False).stdout
    if "manifest.json" in there:  # copied last, so it shows that an earlier copy finished
        return run.say("  already there")
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([sys.executable, "-m", "lakehouse.feeds", "--out", folder], cwd=ROOT, check=True)
        for source in (*PMS, "crm"):
            run.cli("fs", "cp", "-r", "--overwrite", str(Path(folder) / source), f"dbfs:{LANDING}/{source}", quiet=True)
        run.cli("fs", "cp", "--overwrite", str(Path(folder) / "manifest.json"), f"dbfs:{LANDING}/manifest.json")


def store_keys(run):
    """Two random keys, made once. They are never printed or written to disk outside a temporary file."""
    scopes = run.api("get", "/api/2.0/secrets/scopes/list").get("scopes", [])
    if PROFILE not in [s["name"] for s in scopes]:
        run.api("post", "/api/2.0/secrets/scopes/create", {"scope": PROFILE})
    stored = [s["key"] for s in run.api("get", f"/api/2.0/secrets/list?scope={PROFILE}").get("secrets", [])]
    for name in ("token_key", "vault_key"):
        if name not in stored:
            run.api("post", "/api/2.0/secrets/put", {"scope": PROFILE, "key": name, "string_value": secrets.token_hex(24)},
                    quiet=True)


def deploy_and_run(run):
    here, var = ROOT / "lakehouse" / "databricks", f"--var=warehouse_id={run.warehouse}"
    run.cli("bundle", "validate", "-t", "dev", var, cwd=here)
    run.cli("bundle", "deploy", "-t", "dev", var, "--auto-approve", cwd=here)
    run.say("Running the pipeline. This can take 10 to 20 minutes ...")
    done = run.cli("bundle", "run", "refresh", "-t", "dev", var, cwd=here, check=False)
    summary = json.loads(run.cli("bundle", "summary", "-t", "dev", var, "-o", "json", cwd=here, quiet=True).stdout)
    pipeline = summary["resources"]["pipelines"]["lakehouse"]["id"]
    events = run.api("get", f"/api/2.0/pipelines/{pipeline}/events?max_results=250", quiet=True).get("events", [])
    (run.out / "events.json").write_text(json.dumps(events, indent=1), encoding="utf-8")
    if done.returncode:
        for event in events:
            if event.get("level") == "ERROR":
                run.note(json.dumps({k: event.get(k) for k in ("event_type", "message", "error")})[:6000])
        errors = [e.get("message", "") for e in events if e.get("level") == "ERROR"] or [done.stderr.strip()[-600:]]
        raise Failed("The run failed.\n  " + "\n  ".join(errors[:5]))


def results(run):
    from lakehouse.gold import ADDITIVE
    gold = run.sql(f"SELECT property_id, month_end, {', '.join(ADDITIVE)} FROM {SPACE}.gold_property_month")
    (run.out / "property_month.json").write_text(json.dumps(gold), encoding="utf-8")
    found = {"gold_rows": len(gold)}
    for name, query in {
        "tables": f"SELECT table_name, table_type FROM workspace.information_schema.tables WHERE table_schema = 'propintel' ORDER BY 1",
        "outcomes": f"SELECT outcome, count(*) AS n FROM {SPACE}.silver_record_outcomes GROUP BY 1 ORDER BY 1",
        "bronze": f"SELECT source, count(*) AS n, count(DISTINCT file) AS files FROM {SPACE}.bronze_records GROUP BY 1 ORDER BY 1",
        "quarantine": f"SELECT count(*) AS n FROM {SPACE}.silver_quarantine",
        "leasing": f"SELECT sum(leads) AS leads, sum(leads_matched_to_a_lease) AS matched FROM {SPACE}.gold_leasing_month",
    }.items():
        found[name] = run.sql(query)
    found["access"] = access(run)
    return found


def access(run):
    """Take my own roles away, look at the tables as a regional manager would, and always give the roles back."""
    see = f"SELECT region_id, count(*) AS n FROM {SPACE}.gold_property_month GROUP BY 1 ORDER BY 1"
    tokens = f"SELECT count(*) AS n, count_if(email_token = '***') AS masked FROM {SPACE}.silver_lead WHERE email_token IS NOT NULL"
    roles, me = f"{SPACE}.access_roles", "user_name = session_user()"
    mine = [r["role"] for r in run.sql(f"SELECT role FROM {roles} WHERE {me}")]

    def become(names):
        run.sql(f"DELETE FROM {roles} WHERE {me}")
        if names:
            listed = ", ".join("'" + name.replace("'", "''") + "'" for name in names)
            run.sql(f"INSERT INTO {roles} SELECT session_user(), explode(array({listed}))")

    out = {"admin_rows": run.sql(see), "privacy_tokens": run.sql(tokens)}
    region = out["admin_rows"][0]
    try:
        become([])
        out["no_role_rows"], out["no_role_tokens"] = run.sql(see), run.sql(tokens)
        become([f"region:{region['region_id']}"])
        out["region_rows"] = run.sql(see)
    finally:
        become(mine)
    hidden = out["no_role_tokens"][0]
    wrong = [text for text, bad in (
        ("someone with no role sees Gold rows", out["no_role_rows"]),
        ("a regional role does not see exactly its own region", out["region_rows"] != [region] or len(out["admin_rows"]) < 2),
        ("contact tokens are not masked", hidden["masked"] != hidden["n"] or hidden["n"] == "0"),
        ("the privacy role can't read tokens", out["privacy_tokens"][0]["masked"] != "0")) if bad]
    if wrong:
        raise Failed("The access rules do not work: " + "; ".join(wrong))
    return out


def compare(out):
    from lakehouse.gold import ADDITIVE
    from lakehouse.reconcile import differences, from_postgres
    expected = from_postgres(os.environ["PROPINTEL_READER_DSN"])
    rows = json.loads((Path(out) / "property_month.json").read_text(encoding="utf-8"))
    actual = {(r["property_id"], date.fromisoformat(r["month_end"])): {c: r[c] for c in ADDITIVE} for r in rows}
    found = differences(expected, actual)
    print(f"{len(expected)} Postgres rows, {len(actual)} Databricks rows, "
          f"{len(expected) * len(ADDITIVE)} values compared, {len(found)} differences")
    for item in found[:20]:
        print("  ", *item)
    return 1 if found else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host")
    parser.add_argument("--out", default="databricks-out")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    if args.compare:
        return compare(args.out)
    if not args.host:
        parser.error("--host is needed")
    run, started = Run(args.out), time.time()
    try:
        for text, step in (("1/5 Signing in", lambda: sign_in(run, args.host)), ("2/5 Copying the raw files", lambda: load_landing(run)),
                           ("3/5 Storing two random keys", lambda: store_keys(run)), ("4/5 Deploying", lambda: deploy_and_run(run))):
            run.say(text)
            step()
        run.say("5/5 Reading the results and testing the access rules")
        found = results(run)
        (run.out / "results.json").write_text(json.dumps(found, indent=1), encoding="utf-8")
    except (Failed, subprocess.CalledProcessError) as problem:
        run.say(f"FAILED: {problem}")
        return 1
    run.say(f"OK: {found['gold_rows']} Gold rows in {round((time.time() - started) / 60)} minutes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
