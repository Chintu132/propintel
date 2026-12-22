"""Parsing, privacy and mapping rules that need no Spark."""
import json

import pytest

from lakehouse.feeds import person
from lakehouse.normalize import check_mapping, load_mappings, match_community
from lakehouse.parse import parse_file
from lakehouse.privacy import Keys, Masker

KEYS = Keys(b"unit-test-token-key", b"unit-test-vault-key")
MAPPINGS = load_mappings()


def test_the_same_contact_gives_the_same_token_and_another_key_gives_another():
    masker = Masker(KEYS)
    assert masker.token("email", "A.B@Example.invalid ") == masker.token("email", "a.b@example.invalid")
    assert masker.token("phone", "000 555 01234") == masker.token("phone", "000-555-01234")
    other = Masker(Keys(b"another-token-key", b"unit-test-vault-key"))
    assert other.token("email", "a.b@example.invalid") != masker.token("email", "a.b@example.invalid")


def test_the_original_can_only_be_read_with_the_vault_key():
    masker = Masker(KEYS)
    token = masker.token("name", "Avery Fakename00001")
    kind, sealed = masker.found[token]
    assert kind == "name" and "Fakename" not in sealed
    assert KEYS.cipher().decrypt(sealed.encode()) == b"Avery Fakename00001"
    with pytest.raises(Exception):
        Keys(b"x" * 16, b"wrong-vault-key-1").cipher().decrypt(sealed.encode())


def test_keys_are_required_and_never_printed(monkeypatch):
    assert "unit-test" not in repr(KEYS)
    monkeypatch.setenv("LAKEHOUSE_TOKEN_KEY", "same-value-same-value")
    monkeypatch.setenv("LAKEHOUSE_VAULT_KEY", "same-value-same-value")
    with pytest.raises(SystemExit):
        Keys.from_env()


def test_contacts_in_unmapped_text_are_masked_but_ids_dates_and_money_are_not():
    masker = Masker(KEYS)
    masked = masker.text("call 000-555-01234 or mail fake.resident00001@example.invalid")
    assert "555" not in masked and "@" not in masked and masked.count("tok_") == 2
    for plain in ("2025-02-01T12:00:00Z", "2025-01-31 23:30:00", "1,234,567.00", "apt-4167/2025-02-28", "AG990001"):
        assert masker.text(plain) == plain


@pytest.mark.parametrize("source, name, text", [
    ("pms_alpha", "pms_alpha/2025-01-31/agreements.csv", "agreement_ref,holder_name,holder_email\nAG1,{name},{email}\n"),
    ("pms_beta", "pms_beta/x/events.jsonl",
     '{{"seq":1,"op":"insert","table":"contract","at":"x","row":{{"contract_id":"AG1","monthly":1505.10,"occupant":{{"full_name":"{name}","mail":"{email}"}}}}}}\n'),
    ("pms_gamma", "pms_gamma/x/tenancies/page-001.json",
     '{{"endpoint":"tenancies","items":[{{"id":"AG1","contact":"{name}","contact_email":"{email}"}}]}}'),
])
def test_every_file_shape_masks_contacts_and_keeps_other_values(source, name, text):
    who = person(1)
    rows = parse_file(name, text.format(**who).encode(), MAPPINGS[source], KEYS)
    assert len(rows) == 1 and "AG1" in rows[0]["payload"].values()
    assert who["name"] not in json.dumps(rows) and who["email"] not in json.dumps(rows)
    assert len(rows[0]["contacts"]) == 2
    if source == "pms_beta":
        assert rows[0]["payload"]["monthly"] == "1505.10"  # the text the source sent, not a float


def test_broken_text_is_reported_without_its_content():
    rows = parse_file("pms_beta/x/e.jsonl", b'{"seq": 1, fake.resident00001@example.invalid\n', MAPPINGS["pms_beta"], KEYS)
    assert [r["entity"] for r in rows] == ["_unreadable"] and "fake" not in json.dumps(rows)
    rows = parse_file("pms_gamma/x/places/page-001.json", b"<html>busy</html>", MAPPINGS["pms_gamma"], KEYS)
    assert [r["entity"] for r in rows] == ["_unreadable"]
    rows = parse_file("pms_alpha/x/doors.csv", b"a,b\n1\n", MAPPINGS["pms_alpha"], KEYS)
    assert [r["entity"] for r in rows] == ["_unreadable"]


def test_typed_community_names_find_the_right_community():
    names = MAPPINGS["crm"]["community_names"]
    for typed, slug in {"HARBOR POINT": "harbor-point", "Lighthouse": "the-lighthouse", "Ceder Commons": "cedar-commons",
                        "Willow Crek Flats Apts": "willow-creek-flats"}.items():
        assert match_community(typed, names) == slug
    for typed in ("Riverbend Towers", "Pointe", "Sunset", "Test Community", "", None):
        assert match_community(typed, names) is None


def test_a_mapping_with_a_wrong_or_missing_column_is_refused():
    bad = {"source": "x", "entities": {"rooms": {"to": "unit", "key": ["id"], "columns": {"colour": "c"}}}}
    with pytest.raises(ValueError, match="x.rooms: unknown columns .*colour.*missing columns"):
        check_mapping(bad)
