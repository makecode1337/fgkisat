"""Reference vectors for the JavaScript port in static/core.js.

Runs the Python implementation (app/filters.py) on a fixed set of inputs and writes
inputs + expected results to one JSON file. tests/js/parity.test.js
feeds the same inputs to core.js and requires identical results.

    python -m tests.parity_vectors --out vectors.json          # committed snapshot + edge rows
    python -m tests.parity_vectors --out vectors.json --db data/app.db   # live local database
    python -m tests.parity_vectors --snapshot data/app.db      # refresh the committed snapshot

Homes here are made up. Never read the user's real settings in this module. The snapshot
is anonymized (see `anonymize`): it keeps what the filters use, not Metrix's content.
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import tempfile
from datetime import date, datetime
from pathlib import Path

from app.config import Settings
from app.db import connect, init_db
from app.export import build_export
from app.filters import FINLAND_BBOX, Criteria, apply_filters, build_view, summarize_series
from app.geo.distance import Point

SNAPSHOT = Path(__file__).parent / "fixtures" / "parity_db.json"
# Made-up ids start here: above the edge rows (9000001...) and far above Metrix's own ids.
ANON_ID_BASE = 9_300_000
# Made-up names carry Finnish letters, so text handling is still exercised.
ANON_WORDS = ["Äänekoski", "Pöytyä", "Långvik", "Ähtäri", "Kärsämäki", "Ylöjärvi", "Mänttä", "Öja"]
BASE_URL = "https://discgolfmetrix.com"

NOWS = [
    "2026-12-01T12:00:00+00:00",  # the day the committed snapshot was taken
    "2026-12-20T05:30:00+00:00",
    "2027-03-01T21:59:59+00:00",
]
HOMES = [
    None,
    {"lat": 60.1699, "lng": 24.9384},  # Helsinki centre
    {"lat": 65.0121, "lng": 25.4651},  # Oulu centre
    {"lat": 68.9, "lng": 27.0},  # northern Lapland
]
# (now index, home index); every value of each list appears at least once.
COMBOS = [(0, 0), (0, 1), (1, 2), (2, 3), (1, 0), (0, 2), (2, 1), (1, 3)]

# Edge cases the real data may not contain right now. Ids are outside Metrix's range in use.
EDGE_ROWS = [
    dict(id=9000001, name="No end date", date_start="2026-12-05"),
    dict(id=9000002, name="End before start", date_start="2026-12-05", date_end="2026-12-01"),
    dict(id=9000003, name="Only reg end", date_start="2026-12-12", date_end="2026-12-12",
         reg_end="2026-12-20T05:30:00+00:00", lat=60.45, lng=22.27, location_source="course_id"),
    dict(id=9000004, name="Reg start equals now", date_start="2027-01-09", date_end="2027-01-10",
         reg_start="2026-12-01T14:00:00+02:00", reg_end="2027-01-08T23:59:00+02:00", registered_players=72,
         lat=61.5, lng=23.76, location_source="course_registry", location_note="matched by name"),
    dict(id=9000005, name="Zero players, PDGA C", date_start="2026-12-20", date_end="2026-12-20",
         registered_players=0, start_time="18:00", pdga_tier="C"),
    dict(id=9000006, name="Abroad coordinates", date_start="2026-12-21", date_end="2026-12-22",
         lat=40.4168, lng=-3.7038, location_source="course_id"),
    dict(id=9000007, name="Six day event", date_start="2026-12-14", date_end="2026-12-19",
         lat=64.22, lng=27.73, location_source="nominatim"),
    dict(id=9000008, name="Week long event", date_start="2026-12-14", date_end="2026-12-20"),
    dict(id=9000009, name="Mon to Fri", date_start="2026-12-14", date_end="2026-12-18"),
    dict(id=9000010, name="Location source without coordinates", date_start="2026-12-01", date_end="2026-12-01",
         location_source="nominatim", warnings_json='["invalid registration end time"]'),
    dict(id=9000011, name="Edge series → Event A", parent_id=9000013, parent_name="Edge series",
         date_start="2027-02-06", date_end="2027-02-06", start_time="10:00", course_name="Rata Ä → Talvi 9",
         lat=62.24, lng=25.75, location_source="course_id", reg_end="2027-02-05T20:00:00+02:00"),
    dict(id=9000012, name="Edge series → Event B", parent_id=9000013, parent_name="Edge series",
         date_start="2027-02-06", date_end="2027-02-07", start_time=None, course_name="Rata Z"),
    dict(id=9000013, name="Edge series", date_start="2027-02-06", date_end="2027-03-06",
         hidden_reason="series_parent"),
    dict(id=9000014, name="Round of parent", parent_id=9000001, date_start="2026-12-05",
         hidden_reason="round_of_parent"),
    dict(id=9000015, name="", date_start="2026-12-13", date_end="2026-12-13",
         reg_start="2026-12-01T00:00:00+02:00"),
    dict(id=9000016, name="Impossible coordinates", date_start="2026-12-21", date_end="2026-12-21",
         lat=6123456.0, lng=25.0, location_source="course_id"),
    # Registration bounds Metrix gives only roughly (app.metrix.api._registration_bound). Each is
    # undecided at one of NOWS and decided at the others.
    dict(id=9000017, name="Reg end known only to the day", date_start="2026-12-27", date_end="2026-12-27",
         reg_end="2026-12-20T00:00:00+02:00/2026-12-20T23:59:59+02:00"),
    dict(id=9000018, name="Reg start known only to the day", date_start="2027-01-16", date_end="2027-01-16",
         reg_start="2026-12-01T00:00:00+02:00/2026-12-01T23:59:59+02:00", reg_end="2027-01-10T18:00:00+02:00"),
    dict(id=9000019, name="Reg end unreadable", date_start="2027-01-16", date_end="2027-01-16",
         reg_start="2026-12-10T10:00:00+02:00", reg_end="../.."),
    dict(id=9000020, name="Reg end without a time zone", date_start="2027-03-06", date_end="2027-03-06",
         reg_end="2027-03-01T23:00:00+14:00/2027-03-01T23:00:00-12:00"),
    dict(id=9000021, name="Reg start unreadable", date_start="2027-01-16", date_end="2027-01-16",
         reg_start="../..", reg_end="2027-01-10T18:00:00+02:00"),
]

def _in_finland(lat: float, lng: float) -> bool:
    lat_min, lat_max, lng_min, lng_max = FINLAND_BBOX
    return lat_min <= lat <= lat_max and lng_min <= lng <= lng_max


def anonymize(rows: list[dict]) -> list[dict]:
    """Replace everything that identifies a real competition with made-up values.

    Kept: dates, times, registration windows, player counts, PDGA tiers, hidden reasons,
    location sources, warnings and the series structure: what the filters work on.
    Replaced: ids (their order kept), names, series names, course names (the " → " split
    into venue and layout kept), location notes, and coordinates, each place moved a few
    kilometres but kept on the same side of the Finland box.
    """
    rows = sorted(rows, key=lambda r: r["id"])
    ids = sorted({r["id"] for r in rows} | {r["parent_id"] for r in rows if r["parent_id"] is not None})
    new_id = {old: ANON_ID_BASE + i + 1 for i, old in enumerate(ids)}
    new_course = {old: i + 1 for i, old in enumerate(sorted({r["course_id"] for r in rows if r["course_id"]}))}
    series = sorted({r["parent_name"] for r in rows if r["parent_name"]})
    names = {old: f"Sarja {i + 1} {ANON_WORDS[i % len(ANON_WORDS)]}" for i, old in enumerate(series)}
    venues: dict[str, str] = {}
    layouts: dict[str, str] = {}
    notes: dict[str, str] = {}
    places: dict[tuple, tuple] = {}
    rng = random.Random(20261207)

    def label(table: dict, key: str, prefix: str) -> str:
        return table.setdefault(key, f"{prefix} {len(table) + 1}")

    def course(name: str | None) -> str | None:
        if not name:
            return name
        venue, *rest = name.split(" → ")
        return " → ".join([label(venues, venue, "Rata"), *(label(layouts, x, "Layout") for x in rest)])

    def moved(lat: float | None, lng: float | None) -> tuple:
        if lat is None or lng is None:
            return lat, lng
        if (lat, lng) not in places:
            dlat, dlng = rng.uniform(-0.03, 0.03), rng.uniform(-0.05, 0.05)
            new = (round(lat + dlat, 6), round(lng + dlng, 6))
            if _in_finland(*new) != _in_finland(lat, lng):
                new = (round(lat - dlat, 6), round(lng - dlng, 6))
            places[(lat, lng)] = new
        return places[(lat, lng)]

    out = []
    for n, r in enumerate(rows, 1):
        r = dict(r)
        r["id"] = new_id[r["id"]]
        r["parent_id"] = new_id.get(r["parent_id"])
        r["course_id"] = new_course.get(r["course_id"])
        if r["name"]:
            r["name"] = names.get(r["name"]) or f"Kilpailu {n} {ANON_WORDS[n % len(ANON_WORDS)]}"
        r["parent_name"] = names.get(r["parent_name"])
        r["course_name"] = course(r["course_name"])
        r["location_note"] = label(notes, r["location_note"], "Paikka") if r["location_note"] else None
        r["lat"], r["lng"] = moved(r["lat"], r["lng"])
        out.append(r)
    return out


def snapshot(db_path: Path) -> dict:
    """Dump the competitions table of a database (public Metrix data only), anonymized.

    Comments are replaced: organisers write their names and phone numbers there, and the
    tests only need to know whether a comment exists.
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM competitions ORDER BY id")]
    for r in rows:
        if r["comment"]:
            r["comment"] = "Comment text"
    return {"competitions": anonymize(rows)}


def _load(conn, data: dict) -> None:
    for row in data["competitions"] + EDGE_ROWS:
        conn.execute(
            f"INSERT INTO competitions ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
            tuple(row.values()),
        )
    conn.execute(
        "INSERT INTO sync_runs (started_at, finished_at, status) VALUES (?,?,'ok')",
        ("2026-12-01T10:00:00+00:00", "2026-12-01T10:00:05+00:00"),
    )
    conn.commit()


def _criteria_list(views, rng: random.Random) -> list[dict]:
    series = sorted({v.parent_name for v in views if v.parent_name})
    out: list[dict] = [
        {},
        {"include_hidden": True},
        {"date_from": "2026-12-01", "date_to": "2026-12-31"},
        {"date_from": "2026-12-05", "date_to": "2026-12-05"},
        {"weekends_only": True},
        {"weekends_only": True, "include_hidden": True},
        {"min_days": 2},
        {"max_days": 1},
        {"min_days": 2, "max_days": 6},
        {"max_km": 50.0},
        {"max_km": 0.1},
        {"max_km": 2000.0},
        {"registration": "open"},
        {"registration": "not_open"},
        {"series": "Edge series"},
        {"series": "Edge series", "include_hidden": True},
        {"series": "no such series"},
        {"registration": "open", "max_km": 150.0, "weekends_only": True, "min_days": 1},
    ]
    for _ in range(150):
        c: dict = {}
        if rng.random() < 0.4:
            d = date(2026, 11, 15).toordinal() + rng.randrange(0, 190)
            c["date_from"] = date.fromordinal(d).isoformat()
            if rng.random() < 0.7:
                c["date_to"] = date.fromordinal(d + rng.randrange(0, 60)).isoformat()
        elif rng.random() < 0.2:
            c["date_to"] = date.fromordinal(date(2026, 11, 15).toordinal() + rng.randrange(0, 190)).isoformat()
        if rng.random() < 0.2:
            c["min_days"] = rng.randrange(1, 4)
        if rng.random() < 0.2:
            c["max_days"] = rng.randrange(1, 8)
        if rng.random() < 0.4:
            c["max_km"] = rng.choice([10.0, 37.5, 80.0, 120.0, 250.0, 600.0])
        if rng.random() < 0.3:
            c["registration"] = rng.choice(["open", "not_open"])
        if rng.random() < 0.15:
            c["include_hidden"] = True
        if series and rng.random() < 0.1:
            c["series"] = rng.choice(series)
        if rng.random() < 0.25:
            c["weekends_only"] = True
        out.append(c)
    return out


def _to_criteria(c: dict) -> Criteria:
    kw = dict(c)
    for k in ("date_from", "date_to"):
        if kw.get(k):
            kw[k] = date.fromisoformat(kw[k])
    return Criteria(**kw)


def build_vectors(data: dict) -> dict:
    """data: {"competitions": [...]} in database row form."""
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(_env_file=None, data_dir=Path(tmp), metrix_base_url=BASE_URL, window_months=6)
        init_db(settings.db_path)
        conn = connect(settings.db_path)
        _load(conn, data)
        doc = build_export(conn, settings)  # what the browser receives
        # The public file leaves the organiser's comment out (app.export.PLAIN_FIELDS), so the
        # browser never has one; the Python side must not either.
        rows = [{**dict(r), "comment": None} for r in conn.execute("SELECT * FROM competitions ORDER BY id")]
        conn.close()

    rng = random.Random(20261115)
    cases = []
    for ni, hi in COMBOS:
        now = datetime.fromisoformat(NOWS[ni])
        home = Point(**HOMES[hi]) if HOMES[hi] else None
        views = [build_view(r, now, home, base_url=BASE_URL) for r in rows]
        parents = {v.name: {"id": v.id, "url": v.url} for v in views if v.hidden_reason == "series_parent"}
        filters = []
        for c in _criteria_list(views, rng):
            res = apply_filters(views, _to_criteria(c))
            filters.append({
                "criteria": c,
                "ids": [v.id for v in res.items],
                "excluded_unknown": res.excluded_unknown,
                "total_before_filters": res.total_before_filters,
                "series": summarize_series(res.items, parents),
            })
        cases.append({
            "now": NOWS[ni], "home": HOMES[hi],
            "views": [v.to_dict() for v in views], "parents": parents, "filters": filters,
        })

    return {"export": doc, "cases": cases}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, help="write the vectors here")
    ap.add_argument("--db", type=Path, help="use this database instead of the committed snapshot")
    ap.add_argument("--snapshot", type=Path, metavar="DB", help="refresh the committed snapshot from DB")
    args = ap.parse_args(argv)
    if args.snapshot:
        SNAPSHOT.write_text(json.dumps(snapshot(args.snapshot), ensure_ascii=False, indent=0), encoding="utf-8")
        print(f"snapshot written: {SNAPSHOT}")
    if args.out:
        data = snapshot(args.db) if args.db else json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        vectors = build_vectors(data)
        args.out.write_text(json.dumps(vectors, ensure_ascii=False), encoding="utf-8")
        n_filters = sum(len(c["filters"]) for c in vectors["cases"])
        print(
            f"vectors written: {args.out} ({len(vectors['export']['competitions'])} competitions, "
            f"{len(vectors['cases'])} view cases, {n_filters} filter cases)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
