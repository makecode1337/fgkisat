"""The sync against a fake Metrix: one competitions request, venue locations, hiding rules,
safeguards and, above all, what must never be stored or logged.

The client is the real CachingClient (so its disk cache is exercised) on an
httpx.MockTransport; Nominatim is replaced by a lookup table.
"""

import json
import logging
import sqlite3
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.db import SCHEMA_VERSION, connect, init_db, last_successful_sync, session
from app.export import assemble_site, build_export, write_json_atomic
from app.geo import geocode
from app.metrix import sync
from app.metrix.client import CachingClient
from app.metrix.sync import STATE, add_months, compute_hidden, drop_finished, run_sync
from tests.conftest import FIXTURES, TEST_CODE, make_settings

HEL = ZoneInfo("Europe/Helsinki")
NOW = datetime(2027, 1, 15, 10, 0, tzinfo=HEL)  # a Friday
API_TEXT = (FIXTURES / "api_competitions.json").read_text(encoding="utf-8")
COURSES_TEXT = (FIXTURES / "courses_fi_subset.json").read_text(encoding="utf-8")
NOT_PUBLIC = (9100090, 9100091)
LEAK_MARKERS = [b"MUST NOT LEAK", TEST_CODE.encode(), *(str(i).encode() for i in NOT_PUBLIC)]

PUBLIC = {
    9100001, 9100002, 9100010, 9100011, 9100012, 9100020, 9100021, 9100022, 9100030, 9100031, 9100032,
    9100033, 9100034, 9100050, 9100060, 9100061, 9100062, 9100070, 9100080, 9100100, 9100101, 9100102,
    9100110, 9100111, 9100120, 9100121, 9100122,
}
FINISHED = {9100101, 9100110}  # a round a week ago and a competition yesterday
STORED = PUBLIC - FINISHED
HIDDEN = {
    9100010: "series_parent", 9100030: "series_parent", 9100120: "series_parent",
    9100021: "round_of_parent", 9100022: "round_of_parent", 9100032: "round_of_parent",
    9100033: "round_of_parent", 9100102: "round_of_parent",
}


def api_doc(rows=None, errors=()):
    rows = json.loads(API_TEXT)["Competitions"] if rows is None else rows
    return json.dumps({"Competitions": rows, "Errors": list(errors)}, ensure_ascii=False)


def api_rows(drop=(), **changes):
    """Fixture rows without the ids in `drop`; changes={id: {key: value}} edits rows."""
    out = []
    for r in json.loads(API_TEXT)["Competitions"]:
        cid = int(r["ID"])
        if cid in drop:
            continue
        out.append({**r, **changes.get(str(cid), {})})
    return out


class FakeMetrix:
    """Answers the two API calls the sync makes. Unknown requests get a 404."""

    def __init__(self):
        self.api_text = API_TEXT
        self.courses_text = COURSES_TEXT
        self.api_error = None  # an httpx exception class to raise instead of answering
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        content = request.url.params.get("content")
        if content == "competitions":
            if self.api_error:
                raise self.api_error(f"cannot reach {request.url}", request=request)
            return httpx.Response(200, text=self.api_text)
        if content == "courses_list":
            if self.courses_text is None:
                return httpx.Response(503, text="unavailable")
            return httpx.Response(200, text=self.courses_text)
        return httpx.Response(404)

    def api_requests(self):
        return [r for r in self.requests if r.url.params.get("content") == "competitions"]


NOMINATIM = {
    "Sompion koulu, Kerava": [
        {"lat": "60.40", "lon": "25.10", "category": "amenity", "display_name": "Sompion koulu, Kerava"}],
    "Vanha kenttä, Mäntylä": [
        {"lat": "61.50", "lon": "23.70", "category": "leisure", "display_name": "Vanha kenttä, Mäntylä"}],
}
REAL_SEARCH_VENUE = geocode.search_venue  # the env fixture replaces it with the table above


@pytest.fixture
def env(tmp_path, monkeypatch):
    settings = make_settings(tmp_path, window_months=6)
    init_db(settings.db_path)
    metrix = FakeMetrix()
    client = CachingClient(settings.cache_dir, "test-agent", min_interval=0.0)
    real = client._http
    client._http = httpx.Client(transport=httpx.MockTransport(metrix), headers=real.headers)
    real.close()
    queries: list[str] = []

    def nominatim(s, q, limit=2):
        queries.append(q)
        return NOMINATIM.get(q, [])

    monkeypatch.setattr(geocode, "search_venue", nominatim)
    yield SimpleNamespace(settings=settings, metrix=metrix, client=client, queries=queries, tmp=tmp_path)
    client.close()


def run(env, now=NOW, min_interval_s=0.0):
    """One sync. Most tests run several at the same moment, so the interval check is off
    unless a test passes min_interval_s=None (the settings' interval)."""
    return run_sync(env.settings, now=now, client=env.client, min_interval_s=min_interval_s)


def rows(env) -> dict[int, dict]:
    with session(env.settings.db_path) as conn:
        return {r["id"]: dict(r) for r in conn.execute("SELECT * FROM competitions")}


def runs(env) -> list[dict]:
    with session(env.settings.db_path) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM sync_runs ORDER BY id")]


def files_containing(path, needles) -> list[str]:
    hits = []
    for p in path.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            hits += [f"{p.relative_to(path)}: {n!r}" for n in needles if n in data]
    return hits


# ------------------------------------------------------------- end to end


def test_sync_stores_public_upcoming_competitions(env):
    res = run(env)
    assert res["status"] == "ok", res
    assert set(rows(env)) == STORED
    assert (res["public"], res["dropped_not_public"], res["competitions"]) == (27, 2, 25)
    assert res["requests"] == 2  # the competitions API and the course registry
    assert runs(env)[-1]["status"] == "ok" and runs(env)[-1]["requests_made"] == 2


def test_request_covers_a_week_back_and_the_window_ahead(env):
    run(env)
    (req,) = env.metrix.api_requests()
    assert req.url.path == "/api.php"
    assert dict(req.url.params) == {
        "content": "competitions", "code": TEST_CODE, "date1": "2027-01-08",
        "date2": add_months(date(2027, 1, 15), 6).isoformat(), "country_code": "FI",
    }
    assert req.headers["User-Agent"] == "test-agent"


def test_stored_values(env):
    run(env)
    r = rows(env)
    tali = r[9100001]
    assert (tali["name"], tali["date_start"], tali["date_end"], tali["start_time"]) == (
        "Talin talvikisa", "2027-01-23", "2027-01-23", "10:00")
    assert tali["reg_start"] == "2027-01-10T18:00:00+02:00" and tali["reg_end"] == "2027-01-21T21:00:00+02:00"
    assert tali["registered_players"] == 12 and tali["comment"] == "Sauna & kahvi kisan jälkeen"
    assert tali["course_id"] == 64 and tali["warnings_json"] is None
    assert r[9100002]["pdga_tier"] == "C" and r[9100002]["date_end"] == "2027-06-13"
    assert r[9100011]["parent_id"] == 9100010 and r[9100011]["parent_name"] == "Talviliiga 2027"
    assert r[9100070]["course_name"] is None and r[9100070]["comment"] is None
    # A bound without a time is stored as the whole day, not as a guessed moment.
    assert r[9100061]["reg_end"] == "2027-04-15T00:00:00+03:00/2027-04-15T23:59:59+03:00"
    assert json.loads(r[9100060]["warnings_json"]) == ["registration time zone missing"]


def test_series_and_rounds_are_hidden(env):
    run(env)
    assert {cid: r["hidden_reason"] for cid, r in rows(env).items() if r["hidden_reason"]} == HIDDEN


def test_locations(env):
    run(env)
    r = rows(env)
    src = {cid: x["location_source"] for cid, x in r.items()}
    assert src[9100001] == "course_id" and r[9100001]["lat"] == pytest.approx(60.2131, abs=1e-3)
    assert src[9100011] == "course_id"
    assert src[9100012] == "course_registry"  # no course id, but the name is in the registry
    assert src[9100020] == "nominatim" and r[9100020]["lat"] == 60.40  # registry has the id without coordinates
    assert src[9100031] == "nominatim"
    assert src[9100050] is None and r[9100050]["lat"] is None  # course id unknown, name not found
    assert src[9100070] is None  # no course at all
    assert env.queries == ["Sompion koulu, Kerava", "Vanha kenttä, Mäntylä", "Kuusiston DiscGolfPark"]


# ------------------------------------------------------------- Nominatim outage


class FakeNominatim:
    """Nominatim's search on a mock transport: answers from NOMINATIM, or times out when down."""

    def __init__(self):
        self.down = False
        self.broken: str | None = None  # a body to answer every query with, status 200
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectTimeout("timed out", request=request)
        if self.broken is not None:
            return httpx.Response(200, text=self.broken)
        return httpx.Response(200, json=NOMINATIM.get(request.url.params["q"], []))


@pytest.fixture
def nominatim(env, monkeypatch):
    """The real geocode.search_venue and its CachingClient, with Nominatim on a mock transport."""
    fake = FakeNominatim()
    client = CachingClient(env.settings.cache_dir, "test-agent", min_interval=0.0)
    real = client._http
    client._http = httpx.Client(transport=httpx.MockTransport(fake), headers=real.headers)
    real.close()
    monkeypatch.setattr(geocode, "search_venue", REAL_SEARCH_VENUE)
    monkeypatch.setattr(geocode, "_client", client)
    yield fake
    client.close()


def nominatim_placed(env) -> set[int]:
    return {cid for cid, x in rows(env).items() if x["location_source"] == "nominatim"}


def warnings_from(caplog, logger: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == logger and r.levelno >= logging.WARNING]


def test_a_nominatim_outage_costs_one_request_per_run(env, nominatim, caplog):
    """The first failure stops the lookups for the run: during an outage each further query
    would wait for its own timeout (30 s), and a run must fit in the CI time limit."""
    nominatim.down = True
    with caplog.at_level(logging.WARNING):
        assert run(env)["status"] == "ok"
    assert len(nominatim.requests) == 1  # of the three venues that need Nominatim
    assert len(warnings_from(caplog, "app.metrix.client")) == 1
    assert len(warnings_from(caplog, "app.metrix.sync")) == 1  # lookups stopped for this run
    r = rows(env)
    assert r[9100020]["lat"] is None and r[9100031]["lat"] is None
    # The registry still places what it can.
    assert r[9100001]["location_source"] == "course_id" and r[9100012]["location_source"] == "course_registry"

    nominatim.down = False  # the next run tries the venues again
    run(env)
    assert {9100020, 9100031} <= nominatim_placed(env)


def test_an_old_answer_on_disk_does_not_hide_a_nominatim_outage(env, nominatim, caplog):
    """The client falls back to an expired copy when a request fails. For these lookups the
    failure must still show, or each venue with an old answer would cost its own timeout."""
    run(env)
    assert len(nominatim.requests) == 3 and {9100020, 9100031} <= nominatim_placed(env)
    # Thirty-one days on, the answers on disk have expired, and the venues need a lookup again.
    metas = list((env.settings.cache_dir / "nominatim.openstreetmap.org").glob("*.meta.json"))
    assert len(metas) == 3
    for m in metas:
        meta = json.loads(m.read_text(encoding="utf-8"))
        meta["fetched_at"] = (datetime.fromisoformat(meta["fetched_at"]) - timedelta(days=31)).isoformat()
        m.write_text(json.dumps(meta), encoding="utf-8")
    with session(env.settings.db_path) as conn:
        conn.execute(
            "UPDATE competitions SET lat = NULL, lng = NULL, location_source = NULL, location_note = NULL"
            " WHERE location_source = 'nominatim'"
        )
    nominatim.requests.clear()
    nominatim.down = True
    with caplog.at_level(logging.WARNING):
        assert run(env)["status"] == "ok"
    assert len(nominatim.requests) == 1
    assert len(warnings_from(caplog, "app.metrix.sync")) == 1
    # Not even the expired answers are used: these venues wait for the next run.
    assert nominatim_placed(env) == set()


def test_an_unusable_nominatim_answer_is_not_kept_and_stops_the_lookups(env, nominatim):
    nominatim.broken = "<html>Service temporarily unavailable</html>"
    run(env)
    assert len(nominatim.requests) == 1
    assert not list((env.settings.cache_dir / "nominatim.openstreetmap.org").glob("*"))
    nominatim.broken = None  # the next run asks again instead of reading the broken answer
    run(env)
    assert {9100020, 9100031} <= nominatim_placed(env)


# ------------------------------------------------------------------ leaks


def test_nothing_secret_or_private_is_stored_logged_or_published(env, caplog):
    caplog.set_level(logging.DEBUG)
    assert run(env)["status"] == "ok"
    with session(env.settings.db_path) as conn:
        doc = build_export(conn, env.settings)
    text = json.dumps(doc, ensure_ascii=False)
    for marker in LEAK_MARKERS:
        assert marker.decode() not in text
    site = env.tmp / "site"
    write_json_atomic(doc, site / "data" / "competitions.json")
    assemble_site(site)
    # Database, HTTP cache, export and site folder: every file under tmp_path.
    assert files_containing(env.tmp, LEAK_MARKERS) == []
    for marker in LEAK_MARKERS:
        assert marker.decode() not in caplog.text
    assert not set(NOT_PUBLIC) & set(rows(env))


def test_competitions_response_is_not_cached(env):
    """The response holds non-public rows and its URL the code: only the database keeps data."""
    run(env)
    cached = [p for p in env.settings.cache_dir.rglob("*") if p.is_file()]
    assert cached  # the course registry is cached
    assert all(b"Talin talvikisa" not in p.read_bytes() for p in cached)
    hits = files_containing(env.tmp, [b"Talin talvikisa"])
    assert hits and all(h.startswith("app.db") for h in hits)  # app.db or its WAL file


@pytest.mark.parametrize("failure", ["network", "error_response"])
def test_failed_runs_do_not_leak_the_code(env, caplog, failure):
    caplog.set_level(logging.DEBUG)
    if failure == "network":
        env.metrix.api_error = httpx.ConnectError
    else:
        env.metrix.api_text = api_doc(rows=[], errors=[f"Invalid code {TEST_CODE}"])
    res = run(env)
    assert res["status"] == "error"
    assert TEST_CODE not in res["error"]
    assert TEST_CODE not in (STATE.last_error or "")
    assert TEST_CODE not in (runs(env)[-1]["error"] or "")
    assert TEST_CODE not in caplog.text
    assert files_containing(env.tmp, [TEST_CODE.encode()]) == []


# ------------------------------------------------------------- safeguards


@pytest.mark.parametrize("bad", ["empty", "halved", "error", "missing_key", "not_json"])
def test_suspicious_response_keeps_previous_data(env, bad):
    assert run(env)["status"] == "ok"
    before = rows(env)
    if bad == "empty":
        env.metrix.api_text = api_doc(rows=[])
    elif bad == "halved":
        kept = [r for r in json.loads(API_TEXT)["Competitions"] if r["ID"] in ("9100001", "9100002", "9100011")]
        env.metrix.api_text = api_doc(rows=kept)
    elif bad == "error":
        env.metrix.api_text = api_doc(rows=[], errors=["Server busy"])
    elif bad == "missing_key":
        broken = json.loads(API_TEXT)["Competitions"]
        del broken[3]["PlayersCount"]
        env.metrix.api_text = api_doc(rows=broken)
    else:
        env.metrix.api_text = "<html>maintenance</html>"
    res = run(env)
    assert res["status"] == "error", res
    assert rows(env) == before
    assert runs(env)[-1]["status"] == "error"


def test_a_smaller_but_plausible_response_is_accepted(env):
    run(env)
    env.metrix.api_text = api_doc(rows=api_rows(drop={9100070, 9100080, 9100062}))
    assert run(env)["status"] == "ok"
    assert {9100070, 9100080, 9100062}.isdisjoint(rows(env))  # gone from Metrix: gone here


def test_missing_code_fails_without_a_request(env):
    env.settings = make_settings(env.tmp, metrix_integration_code=None)
    res = run(env)
    assert res["status"] == "error" and "METRIX_INTEGRATION_CODE" in res["error"]
    assert env.metrix.requests == []


# ---------------------------------------------------------- repeated runs


def test_second_run_reuses_locations_and_the_cached_registry(env):
    run(env)
    first = rows(env)
    env.queries.clear()
    res = run(env)
    assert res["status"] == "ok" and res["requests"] == 1  # the registry came from the disk cache
    assert env.queries == ["Kuusiston DiscGolfPark"]  # only the venue still without a location
    second = rows(env)
    for cid in STORED:
        assert (second[cid]["lat"], second[cid]["location_source"]) == (first[cid]["lat"], first[cid]["location_source"])


def test_changed_course_resets_the_location(env):
    run(env)
    env.queries.clear()
    env.metrix.api_text = api_doc(rows=api_rows(**{"9100031": {"CourseName": "Uusi kenttä, Mäntylä"}}))
    run(env)
    r = rows(env)
    assert r[9100031]["lat"] is None and r[9100031]["location_source"] is None
    assert "Uusi kenttä, Mäntylä" in env.queries
    assert r[9100034]["location_source"] == "nominatim"  # same old venue: kept without a new query
    assert "Vanha kenttä, Mäntylä" not in env.queries


def test_registry_failure_does_not_stop_the_sync(env):
    env.metrix.courses_text = None
    res = run(env)
    assert res["status"] == "ok"
    r = rows(env)
    assert r[9100001]["lat"] is None  # course id known only to the registry
    assert r[9100020]["location_source"] is None  # without the registry there is no city for the query
    assert set(r) == STORED


def test_without_the_registry_nothing_is_placed_until_it_is_back(env):
    """A lookup without the registry would lack the course's exact coordinates and the city the
    query needs, and its answer would be kept for good: the rows wait for the registry instead."""
    env.metrix.courses_text = None
    run(env)
    assert env.queries == []
    assert all(x["lat"] is None for x in rows(env).values())
    env.metrix.courses_text = COURSES_TEXT
    (marker,) = env.settings.cache_dir.rglob("*.attempt")  # a day after the failed attempt
    marker.write_text((datetime.fromisoformat(marker.read_text()) - timedelta(hours=24)).isoformat())
    run(env)
    r = rows(env)
    assert r[9100001]["location_source"] == "course_id"
    assert r[9100020]["location_source"] == "nominatim" and "Sompion koulu, Kerava" in env.queries  # with the city


def test_a_failing_registry_is_asked_at_most_once_a_day(env):
    """Metrix allows the course registry once a day, and a failed attempt counts."""
    env.metrix.courses_text = None
    run(env)
    env.metrix.courses_text = COURSES_TEXT
    run(env)  # the registry is back, but a day has not passed
    registry_requests = [r for r in env.metrix.requests if r.url.params.get("content") == "courses_list"]
    assert len(registry_requests) == 1
    assert rows(env)[9100001]["lat"] is None
    (marker,) = env.settings.cache_dir.rglob("*.attempt")
    marker.write_text((datetime.fromisoformat(marker.read_text()) - timedelta(hours=24)).isoformat())
    run(env)
    assert len([r for r in env.metrix.requests if r.url.params.get("content") == "courses_list"]) == 2
    assert rows(env)[9100001]["location_source"] == "course_id"


def test_a_registry_answer_that_is_not_a_registry_is_not_kept(env):
    env.metrix.courses_text = "<html>Metrix is down for maintenance</html>"
    run(env)
    assert rows(env)[9100001]["lat"] is None
    assert not list(env.settings.cache_dir.rglob("*.body"))
    env.metrix.courses_text = COURSES_TEXT
    (marker,) = env.settings.cache_dir.rglob("*.attempt")  # the failed attempt still counts
    marker.write_text((datetime.fromisoformat(marker.read_text()) - timedelta(hours=24)).isoformat())
    run(env)
    assert rows(env)[9100001]["location_source"] == "course_id"


def test_finished_competitions_leave_on_a_later_run(env):
    run(env)
    run(env, now=datetime(2027, 1, 21, 9, 0, tzinfo=HEL))
    r = rows(env)
    assert 9100050 not in r and 9100100 not in r and 9100102 not in r  # ended 20.1. and 15.1.
    assert 9100001 in r and 9100010 in r  # 23.1. and a series running until March


# ---------------------------------------------------------- hiding rules


def _db(tmp_path):
    p = tmp_path / "t.db"
    init_db(p)
    return connect(p)


def _ins(conn, cid, start, end=None, parent=None):
    conn.execute(
        "INSERT INTO competitions (id, parent_id, name, date_start, date_end) VALUES (?,?,?,?,?)",
        (cid, parent, f"c{cid}", start, end or start),
    )


def _hidden(conn):
    return {r[0]: r[1] for r in conn.execute("SELECT id, hidden_reason FROM competitions")}


def test_series_parent_hidden_and_events_shown(tmp_path):
    conn = _db(tmp_path)
    _ins(conn, 1, "2027-01-01", "2027-03-01")
    _ins(conn, 2, "2027-01-08", parent=1)
    _ins(conn, 3, "2027-02-08", parent=1)
    compute_hidden(conn)
    assert _hidden(conn) == {1: "series_parent", 2: None, 3: None}


def test_rounds_of_one_event_hidden(tmp_path):
    conn = _db(tmp_path)
    _ins(conn, 1, "2027-01-01", "2027-01-02")
    _ins(conn, 2, "2027-01-01", parent=1)
    _ins(conn, 3, "2027-01-02", parent=1)
    compute_hidden(conn)
    assert _hidden(conn) == {1: None, 2: "round_of_parent", 3: "round_of_parent"}


@pytest.mark.parametrize(("end", "series"), [("2027-01-08", False), ("2027-01-09", True)])
def test_seven_days_is_one_event_eight_is_a_series(tmp_path, end, series):
    conn = _db(tmp_path)
    _ins(conn, 1, "2027-01-01", end)
    _ins(conn, 2, "2027-01-01", parent=1)
    compute_hidden(conn)
    assert _hidden(conn) == ({1: "series_parent", 2: None} if series else {1: None, 2: "round_of_parent"})


def test_span_includes_the_children(tmp_path):
    """A parent without its own end date is still a series when its events span weeks."""
    conn = _db(tmp_path)
    _ins(conn, 1, "2027-01-01")
    _ins(conn, 2, "2027-01-01", parent=1)
    _ins(conn, 3, "2027-01-29", parent=1)
    compute_hidden(conn)
    assert _hidden(conn) == {1: "series_parent", 2: None, 3: None}


def test_three_levels_and_inheritance(tmp_path):
    conn = _db(tmp_path)
    _ins(conn, 1, "2027-03-06", "2027-05-29")  # series
    _ins(conn, 2, "2027-03-06", "2027-03-07", parent=1)  # event of the series
    _ins(conn, 3, "2027-03-06", parent=2)  # its rounds
    _ins(conn, 4, "2027-03-07", parent=2)
    _ins(conn, 5, "2027-03-07", parent=4)  # below a round: hidden too
    _ins(conn, 6, "2027-05-29", parent=1)
    compute_hidden(conn)
    assert _hidden(conn) == {1: "series_parent", 2: None, 3: "round_of_parent", 4: "round_of_parent",
                             5: "round_of_parent", 6: None}


def test_event_whose_parent_is_missing_is_shown(tmp_path):
    conn = _db(tmp_path)
    _ins(conn, 2, "2027-01-08", parent=999)
    compute_hidden(conn)
    assert _hidden(conn) == {2: None}


def test_parent_cycle_does_not_hang(tmp_path):
    conn = _db(tmp_path)
    _ins(conn, 1, "2027-01-01", parent=2)
    _ins(conn, 2, "2027-01-01", parent=1)
    _ins(conn, 3, "2027-01-01", parent=3)
    compute_hidden(conn)
    assert drop_finished(conn, date(2026, 12, 1)) == 0
    assert _hidden(conn) == {1: None, 2: None, 3: None}


def test_hidden_reasons_are_recomputed(tmp_path):
    conn = _db(tmp_path)
    _ins(conn, 1, "2027-01-01", "2027-01-02")
    _ins(conn, 2, "2027-01-01", parent=1)
    compute_hidden(conn)
    conn.execute("DELETE FROM competitions WHERE id=1")
    compute_hidden(conn)
    assert _hidden(conn) == {2: None}


def test_drop_finished_keeps_ongoing_events_and_their_parents(tmp_path):
    conn = _db(tmp_path)
    today = date(2027, 1, 15)
    _ins(conn, 1, "2027-01-14")  # yesterday: gone
    _ins(conn, 2, "2027-01-15")  # today: kept
    _ins(conn, 3, "2027-01-08", "2027-01-15")  # started a week ago, ends today: kept
    _ins(conn, 4, "2027-01-08", parent=3)  # its first round: gone
    _ins(conn, 5, "2027-01-15", parent=3)  # its last round: kept
    _ins(conn, 6, "2027-01-01", "2027-01-02")  # parent dates in the past...
    _ins(conn, 7, "2027-02-01", parent=6)  # ...but an upcoming child: kept
    assert drop_finished(conn, today) == 2
    assert sorted(_hidden(conn)) == [2, 3, 5, 6, 7]


def test_add_months_clamps_day():
    assert add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    assert add_months(date(2026, 11, 11), 6) == date(2027, 5, 11)
    assert add_months(date(2026, 12, 1), 11) == date(2027, 11, 1)


# ---------------------------------------------------------------- schema


def test_old_database_layout_is_replaced(tmp_path):
    p = tmp_path / "old.db"
    conn = sqlite3.connect(p)
    conn.executescript("""
        CREATE TABLE competitions (id INTEGER PRIMARY KEY, name TEXT, list_divisions_json TEXT, is_sfl INTEGER);
        CREATE TABLE competition_divisions (competition_id INTEGER, code TEXT, name TEXT, conditions TEXT);
        CREATE TABLE drive_cache (home_key TEXT, dest_key TEXT, km REAL, minutes REAL, fetched_at TEXT,
            PRIMARY KEY (home_key, dest_key));
        CREATE TABLE sync_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT,
            status TEXT, requests_made INTEGER, competitions INTEGER, without_coordinates INTEGER, error TEXT);
        INSERT INTO competitions VALUES (1, 'old', '["MPO"]', 1);
        INSERT INTO competition_divisions VALUES (1, 'MPO', 'Open', 'all');
        INSERT INTO drive_cache VALUES ('60.1,24.9', '61.5,23.8', 175.0, 130.0, '2026-11-15T10:00:00+00:00');
        INSERT INTO sync_runs (started_at, finished_at, status) VALUES ('2026-11-15', '2026-11-15', 'ok');
    """)
    conn.commit()
    conn.close()

    init_db(p)
    conn = connect(p)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    cols = {r[1] for r in conn.execute("PRAGMA table_info(competitions)")}
    assert {"parent_id", "pdga_tier", "seen_run"} <= cols and "is_sfl" not in cols
    assert conn.execute("SELECT COUNT(*) FROM competitions").fetchone()[0] == 0
    assert conn.execute("SELECT name FROM sqlite_master WHERE name='competition_divisions'").fetchone() is None
    assert conn.execute("SELECT COUNT(*) FROM drive_cache").fetchone()[0] == 1  # kept
    # The old runs described data that is gone: no "successful sync" for an empty table. Only
    # the time of the last request is carried over (see below).
    assert [r["status"] for r in conn.execute("SELECT status FROM sync_runs")] == ["carried_over"]


def old_database(path, runs, version=SCHEMA_VERSION - 1):
    """A database of the previous layout version holding these (started_at, status,
    requests_made) runs."""
    init_db(path)
    conn = connect(path)
    conn.executemany("INSERT INTO sync_runs(started_at, status, requests_made) VALUES (?, ?, ?)", runs)
    conn.execute(f"PRAGMA user_version = {version}")
    conn.commit()
    conn.close()


def test_a_new_layout_keeps_the_time_of_the_last_request(tmp_path):
    """Metrix allows one request in 3 hours: the interval holds across a layout change."""
    p = tmp_path / "old.db"
    old_database(p, [
        ("2027-01-15T08:00:00+02:00", "ok", 1),
        ("2027-01-15T09:00:00+02:00", "error", 1),  # failed after sending its request: counts
        ("2027-01-15T10:00:00+02:00", "error", 0),  # failed before sending anything: does not
    ])
    init_db(p)
    with session(p) as conn:
        assert [dict(r) for r in conn.execute("SELECT started_at, status, requests_made FROM sync_runs")] == [
            {"started_at": "2027-01-15T09:00:00+02:00", "status": "carried_over", "requests_made": 1}
        ]
        assert last_successful_sync(conn) is None  # nothing to publish until the next sync
        at_11 = datetime(2027, 1, 15, 11, 0, tzinfo=HEL)
        assert sync.seconds_until_request_allowed(conn, at_11, 3 * 3600) == 3600


def test_a_database_without_runs_carries_nothing_over(tmp_path):
    init_db(tmp_path / "new.db")
    old_database(tmp_path / "old.db", [])
    init_db(tmp_path / "old.db")
    for name in ("new.db", "old.db"):
        with session(tmp_path / name) as conn:
            assert conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 0, name


RUNS_TABLE = "CREATE TABLE sync_runs (id INTEGER PRIMARY KEY, started_at TEXT, status TEXT, requests_made INTEGER);"


@pytest.mark.parametrize("script", [
    RUNS_TABLE + "INSERT INTO sync_runs(started_at, status, requests_made) VALUES ('2027-01-15', 'ok', 1);",
    RUNS_TABLE + "INSERT INTO sync_runs(started_at, status, requests_made) VALUES ('yesterday', 'ok', 1);",
    RUNS_TABLE + "INSERT INTO sync_runs(started_at, status, requests_made) VALUES (NULL, 'ok', 1);",
    "CREATE TABLE sync_runs (id INTEGER PRIMARY KEY, started TEXT); INSERT INTO sync_runs(started) VALUES ('x');",
], ids=["no offset", "not a time", "null", "other layout"])
def test_an_unreadable_last_request_time_counts_as_a_request_just_now(tmp_path, script):
    """Rather than let a request go out at once, the next one waits a full interval."""
    p = tmp_path / "old.db"
    conn = sqlite3.connect(p)
    conn.executescript(script)
    conn.close()
    before = datetime.now(UTC)
    init_db(p)
    with session(p) as conn:
        (row,) = conn.execute("SELECT started_at, status FROM sync_runs").fetchall()
    assert row["status"] == "carried_over"
    assert before <= datetime.fromisoformat(row["started_at"]) <= datetime.now(UTC)


def test_after_a_layout_change_the_next_request_waits_for_the_interval(env):
    assert run(env, min_interval_s=None)["status"] == "ok"
    with session(env.settings.db_path) as conn:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION - 1}")
    init_db(env.settings.db_path)  # as the next export does first
    sent = len(env.metrix.api_requests())
    assert run(env, now=NOW + timedelta(hours=1), min_interval_s=None)["status"] == "too_soon"
    assert len(env.metrix.api_requests()) == sent
    assert run(env, now=NOW + timedelta(hours=3), min_interval_s=None)["status"] == "ok"
    assert len(env.metrix.api_requests()) == sent + 1


def test_current_database_survives_init(tmp_path):
    p = tmp_path / "t.db"
    init_db(p)
    conn = connect(p)
    _ins(conn, 1, "2027-01-01")
    conn.commit()
    conn.close()
    init_db(p)
    assert connect(p).execute("SELECT COUNT(*) FROM competitions").fetchone()[0] == 1


# ------------------------------------------------------------------ request interval


def test_no_request_within_the_interval(env):
    assert run(env, min_interval_s=None)["status"] == "ok"
    sent = len(env.metrix.requests)
    r = run(env, now=NOW + timedelta(hours=2, minutes=59), min_interval_s=None)
    assert r == {"status": "too_soon", "retry_after_s": 60}
    assert len(env.metrix.requests) == sent and len(runs(env)) == 1
    assert run(env, now=NOW + timedelta(hours=3), min_interval_s=None)["status"] == "ok"


def test_a_failed_request_waits_the_same_interval(env):
    env.metrix.api_error = httpx.ConnectError
    assert run(env, min_interval_s=None)["status"] == "error"
    env.metrix.api_error = None
    assert run(env, now=NOW + timedelta(hours=1), min_interval_s=None)["status"] == "too_soon"
    assert len(env.metrix.api_requests()) == 1


def test_a_run_that_sent_nothing_does_not_count(env):
    no_code = env.settings.model_copy(update={"metrix_integration_code": None})
    assert run_sync(no_code, now=NOW, client=env.client)["status"] == "error"
    assert env.metrix.requests == []
    assert run(env, now=NOW + timedelta(minutes=1), min_interval_s=None)["status"] == "ok"


def test_an_interrupted_run_counts(env):
    """A run left 'running' (its process died) may have sent its request."""
    with session(env.settings.db_path) as conn:
        conn.execute("INSERT INTO sync_runs (started_at, status) VALUES (?, 'running')", (NOW.isoformat(),))
    assert run(env, now=NOW + timedelta(hours=1), min_interval_s=None)["status"] == "too_soon"
    assert env.metrix.requests == []


# ------------------------------------------------------------------ the lock


def test_a_database_error_at_the_start_releases_the_lock(env):
    """If the run cannot even be recorded ("database is locked"), the next one must still start."""
    with session(env.settings.db_path) as conn:
        conn.execute(
            "CREATE TRIGGER refuse_runs BEFORE INSERT ON sync_runs BEGIN SELECT RAISE(ABORT, 'database is locked'); END"
        )
    with pytest.raises(sqlite3.Error, match="database is locked"):
        run(env)
    assert not STATE.running and not STATE.lock.locked()
    assert env.metrix.requests == []
    with session(env.settings.db_path) as conn:
        conn.execute("DROP TRIGGER refuse_runs")
    assert run(env)["status"] == "ok"


def test_a_failing_client_setup_releases_the_lock(env, monkeypatch):
    def no_client(*args, **kwargs):
        raise OSError("too many open files")

    monkeypatch.setattr(sync, "CachingClient", no_client)
    with pytest.raises(OSError):
        run_sync(env.settings, now=NOW, min_interval_s=0.0)  # no client passed: run_sync makes its own
    assert not STATE.running and not STATE.lock.locked()
    assert runs(env) == []


def test_comments_are_not_stored_when_turned_off(env):
    """The publish workflow keeps its database in the Actions cache: no organiser comments there."""
    no_comments = env.settings.model_copy(update={"store_comments": False})
    assert run_sync(no_comments, now=NOW, client=env.client)["status"] == "ok"
    stored = rows(env)
    assert stored and all(r["comment"] is None for r in stored.values())
    assert b"Sauna & kahvi" not in env.settings.db_path.read_bytes()
