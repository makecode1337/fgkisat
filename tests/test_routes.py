"""The local server version's API. Skipped where FastAPI is not installed (the publish job)."""

import json
import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app import settings_store  # noqa: E402
from app.api import routes  # noqa: E402
from app.db import connect, init_db  # noqa: E402
from app.filters import CompetitionView  # noqa: E402
from app.geo import geocode  # noqa: E402
from app.main import app  # noqa: E402
from app.metrix.client import CachingClient  # noqa: E402
from tests.conftest import make_settings  # noqa: E402


@pytest.fixture
def server(tmp_path, monkeypatch):
    s = make_settings(tmp_path, driving_enabled=False)
    init_db(s.db_path)
    conn = connect(s.db_path)
    conn.execute(
        "INSERT INTO competitions (id, name, date_start, date_end, course_name, lat, lng, location_source, "
        "reg_end, registered_players, pdga_tier) VALUES (1, 'Kisa', '2099-06-01', '2099-06-01', 'Rata', "
        "60.2, 24.9, 'course_id', '2099-05-30T20:00:00+03:00', 5, 'C')"
    )
    conn.commit()
    conn.close()
    calls = []
    started = threading.Event()

    def fake_sync(settings, **kw):
        calls.append((settings, kw))
        started.set()
        return {"status": "ok"}

    monkeypatch.setattr(routes, "get_settings", lambda: s)
    monkeypatch.setattr(routes, "run_sync", fake_sync)
    monkeypatch.setattr(routes, "_last_manual_refresh", None)
    return TestClient(app, base_url="http://127.0.0.1:8765"), s, calls, started


def add_run(settings, started_at, status="ok"):
    conn = connect(settings.db_path)
    conn.execute(
        "INSERT INTO sync_runs (started_at, finished_at, status) VALUES (?, ?, ?)",
        (started_at.isoformat(), started_at.isoformat(), status),
    )
    conn.commit()
    conn.close()


def test_competitions(server):
    client, *_ = server
    data = client.get("/api/competitions").json()
    assert data["count"] == 1 and "eligibility_available" not in data
    (item,) = data["items"]
    assert set(item) == set(CompetitionView.__dataclass_fields__)
    assert (item["pdga_tier"], item["registration_status"]) == ("C", "open")
    assert data["excluded_unknown"] == {"registration": 0, "duration": 0, "distance": 0}


def test_address_search_with_an_unusable_answer_fails_cleanly(server, monkeypatch):
    client, s, *_ = server
    nominatim = CachingClient(s.cache_dir, "test-agent", min_interval=0.0)
    real = nominatim._http
    nominatim._http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>busy</html>")))
    real.close()
    monkeypatch.setattr(geocode, "_client", nominatim)
    try:
        r = client.get("/api/geocode", params={"q": "Helsinki"})
    finally:
        nominatim.close()
    assert r.status_code == 502
    assert not [p for p in s.cache_dir.rglob("*") if p.is_file()]  # nothing kept to be read again


def test_impossible_coordinates_do_not_break_the_list(server):
    """One course with a typing error in its coordinates must not take every competition down."""
    client, s, *_ = server
    settings_store.set_home(s.settings_file, 60.17, 24.94, "Koti")
    conn = connect(s.db_path)
    conn.execute(
        "INSERT INTO competitions (id, name, date_start, date_end, lat, lng, location_source) "
        "VALUES (2, 'Kisa 2', '2099-06-02', '2099-06-02', 6123456.0, 25.0, 'course_id')"
    )
    conn.commit()
    conn.close()
    r = client.get("/api/competitions")
    assert r.status_code == 200
    items = {i["id"]: i for i in r.json()["items"]}
    assert items[1]["distance_km"] is not None
    assert items[2]["distance_km"] is None and items[2]["coords_suspicious"] is True


def test_unknown_filters_of_earlier_versions_are_ignored(server):
    client, *_ = server
    assert client.get("/api/competitions?sfl=yes&divisions=MPO&hide_full=true&eligibility=yes").json()["count"] == 1


def test_removed_routes_are_gone(server):
    client, *_ = server
    assert client.get("/api/divisions").status_code == 404
    assert client.get("/api/profile").status_code == 404
    assert client.put("/api/profile", json={"metrix_rating": 900}).status_code in (404, 405)


def test_refresh_waits_an_hour_after_the_last_run(server):
    client, s, calls, _ = server
    add_run(s, datetime.now(UTC) - timedelta(minutes=20))
    r = client.post("/api/refresh").json()
    assert r["started"] is False and r["reason"] == "cooldown"
    assert 39 * 60 <= r["retry_after_s"] <= 40 * 60
    assert calls == []


def test_refresh_starts_a_sync_when_the_last_run_is_old(server):
    client, s, calls, started = server
    add_run(s, datetime.now(UTC) - timedelta(hours=4))
    assert client.post("/api/refresh").json() == {"started": True}
    assert started.wait(5) and len(calls) == 1
    # A second click right after is refused, even before the run is in the database.
    assert client.post("/api/refresh").json()["reason"] == "cooldown"


def test_short_fetch_intervals_are_raised(tmp_path):
    """Metrix allows one request every few hours; settings cannot ask for more."""
    s = make_settings(tmp_path, manual_refresh_cooldown_s=60, sync_interval_hours=0.5)
    assert s.manual_refresh_cooldown_s == 3600 and s.sync_interval_hours == 3.0


def test_old_profile_is_dropped_from_the_settings_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"profile": {"birth_year": 1985, "gender": "F"}}), encoding="utf-8")
    settings_store.set_home(path, 61.5, 23.8, "Koti")
    assert json.loads(path.read_text(encoding="utf-8")) == {"home": {"lat": 61.5, "lng": 23.8, "label": "Koti"}}


def test_other_host_names_are_refused(server):
    """DNS rebinding: a foreign domain resolving to 127.0.0.1 must not read the home location."""
    client, *_ = server
    assert client.get("/api/home", headers={"host": "evil.example"}).status_code == 400
    assert client.get("/api/home", headers={"host": "localhost:8765"}).status_code == 200


def test_writes_from_other_pages_are_refused(server):
    client, s, calls, _ = server
    r = client.post("/api/refresh", headers={"origin": "https://evil.example"})
    assert r.status_code == 403 and calls == []
    assert client.post("/api/refresh", headers={"origin": "http://127.0.0.1:8765"}).json() == {"started": True}


@pytest.mark.parametrize("origin", [
    "http://localhost:3000",  # another server on this machine
    "http://127.0.0.1:8080",
    "https://127.0.0.1:8765",  # another scheme
    "http://localhost:8765",  # this server under its other name is another origin to the browser
    "http://127.0.0.1",  # port 80
    "http://127.0.0.1:notaport",
    "null",  # a sandboxed frame or a local file
])
def test_writes_from_another_local_origin_are_refused(server, origin):
    """The whole origin must be this server's: a page from another port on this machine is
    another site, and could otherwise start fetches or change the home location."""
    client, s, calls, _ = server
    settings_store.set_home(s.settings_file, 60.17, 24.94, "Koti")
    for method, path, body in (
        ("POST", "/api/refresh", None),
        ("PUT", "/api/home", {"lat": 61.5, "lng": 23.8, "label": "Muu"}),
        ("DELETE", "/api/home", None),
    ):
        r = client.request(method, path, headers={"origin": origin}, json=body)
        assert r.status_code == 403, (method, path)
    assert calls == []
    assert client.get("/api/home").json()["label"] == "Koti"


def test_writes_from_this_server_are_allowed_under_either_name(server):
    client, s, calls, _ = server
    headers = {"origin": "http://localhost:8765", "host": "localhost:8765"}
    assert client.put("/api/home", headers=headers, json={"lat": 61.5, "lng": 23.8, "label": "Muu"}).status_code == 200
    headers = {"origin": "http://127.0.0.1:8765"}
    assert client.delete("/api/home", headers=headers).status_code == 200
