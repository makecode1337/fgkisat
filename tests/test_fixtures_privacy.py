"""Test data must not carry personal details or competitions that are not public."""

import json
import re

import pytest

from tests.conftest import FIXTURES

FILES = sorted(p for p in FIXTURES.rglob("*") if p.is_file())
# Finnish phone numbers ("040 123 4567", "+358 40 1234567", "09 123 4567"), but not the
# digits after a decimal point in coordinates.
PHONE = re.compile(r"(?<![\d.])(?:\+358\s?|0)\d{1,2}[\s-]?\d{3,4}[\s-]?\d{3,4}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}")


def test_patterns_find_what_they_should():
    for s in ("040 123 4567", "0401234567", "+358 40 123 4567", "+358401234567", "09 123 4567", "050-123 4567"):
        assert PHONE.search(s), s
    for s in ("26.052204443432544", "60.21315136048605", "2026-12-01", "3846676", "+02:00", "18 - Par 56"):
        assert not PHONE.search(s), s
    assert EMAIL.search("etunimi.sukunimi@example.fi")


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_no_phone_numbers_or_email_addresses(path):
    text = path.read_text(encoding="utf-8")
    assert [m.group(0) for m in PHONE.finditer(text)] == []
    assert EMAIL.findall(text) == []


@pytest.mark.parametrize("path", [p for p in FILES if p.name != "api_competitions.json"], ids=lambda p: p.name)
def test_no_competitions_that_are_not_public(path):
    assert "link-only" not in path.read_text(encoding="utf-8")


def test_api_fixture_is_made_up():
    """Its rows are invented, with ids far above the ones Metrix uses."""
    rows = json.loads((FIXTURES / "api_competitions.json").read_text(encoding="utf-8"))["Competitions"]
    assert all(int(r["ID"]) >= 9_000_000 for r in rows)


def test_snapshot_comments_are_replaced():
    rows = json.loads((FIXTURES / "parity_db.json").read_text(encoding="utf-8"))["competitions"]
    assert {r["comment"] for r in rows} <= {None, "Comment text"}


def test_snapshot_is_anonymized():
    """parity_db.json comes from real public data; only made-up names and ids may remain."""
    rows = json.loads((FIXTURES / "parity_db.json").read_text(encoding="utf-8"))["competitions"]
    word = r"[A-Za-zÅÄÖåäö]+"
    for r in rows:
        assert r["id"] > 9_300_000 and (r["parent_id"] is None or r["parent_id"] > 9_300_000), r["id"]
        assert r["name"] == "" or re.fullmatch(rf"(Kilpailu|Sarja) \d+ {word}", r["name"]), r["name"]
        assert r["parent_name"] is None or re.fullmatch(rf"Sarja \d+ {word}", r["parent_name"]), r["parent_name"]
        assert r["course_name"] is None or re.fullmatch(r"Rata \d+( → Layout \d+)*", r["course_name"]), r["course_name"]
        assert r["location_note"] is None or re.fullmatch(r"Paikka \d+", r["location_note"]), r["location_note"]
        assert r["course_id"] is None or r["course_id"] < 1000
