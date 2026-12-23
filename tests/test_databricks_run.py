"""The Databricks script's own checks, with a stand-in for the workspace."""
import re

import pytest

from scripts import databricks_run as script

HOST = "https://dbc-1.cloud.databricks.com"


class Workspace:
    """Answers the access queries the way the row filter and the mask should, or badly on purpose."""

    def __init__(self, roles, filters=True, masks=True):
        self.roles, self.filters, self.masks, self.seen = list(roles), filters, masks, []

    def sql(self, query):
        if query.startswith("SELECT role"):
            return [{"role": r} for r in self.roles]
        if query.startswith("DELETE"):
            self.roles = []
        elif query.startswith("INSERT"):
            self.roles += re.findall(r"'([^']+)'", query)
        elif "gold_property_month" in query:
            self.seen.append(list(self.roles))
            return [{"region_id": r, "n": "5"} for r in ("north", "south")
                    if not self.filters or "admin" in self.roles or f"region:{r}" in self.roles]
        else:
            return [{"n": "9", "masked": "0" if not self.masks or "privacy" in self.roles else "9"}]


def test_access_check_uses_exact_roles_and_restores_them():
    mine = ["admin", "privacy", "region:south"]
    space = Workspace(mine)
    script.access(space)
    assert space.roles == mine and space.seen == [mine, [], ["region:north"]]


@pytest.mark.parametrize("fault, message", [({"filters": False}, "no role sees"), ({"masks": False}, "not masked")])
def test_access_check_fails_when_a_rule_does_not_work(fault, message):
    space = Workspace(["admin", "privacy"], **fault)
    with pytest.raises(script.Failed, match=message):
        script.access(space)
    assert space.roles == ["admin", "privacy"]


def test_a_profile_for_another_workspace_is_refused(tmp_path, monkeypatch):
    config = tmp_path / "cfg"
    config.write_text(f"[DEFAULT]\n[propintel]\nhost = {HOST}\n", encoding="utf-8")
    monkeypatch.setenv("DATABRICKS_CONFIG_FILE", str(config))
    calls = []

    class Stub:
        warehouse = None

        def cli(self, *args, **options):
            calls.append(args)
            return type("Done", (), {"returncode": 0})()

        def api(self, *args):
            return {"warehouses": [{"id": "w"}]}

    with pytest.raises(script.Failed, match="Nothing was changed"):
        script.sign_in(Stub(), "https://dbc-2.cloud.databricks.com")
    assert not calls
    script.sign_in(Stub(), HOST + "/")
    assert calls
