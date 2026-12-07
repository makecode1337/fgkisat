import json
from datetime import UTC, datetime

import pytest

from app.config import Settings
from app.db import init_db
from app.filters import build_view
from app.geo import routing
from app.geo.distance import Point
from app.geo.routing import DrivingProvider, RoutingError, parse_route, parse_table, route_url, table_url
from app.metrix.client import FetchError, _safe_url_for_log

HOME = Point(60.16991, 24.93841)
TAMPERE = Point(61.4978, 23.7610)
OULU = Point(65.0121, 25.4651)
NOW = datetime(2026, 11, 12, tzinfo=UTC)


def table_json(pairs):
    return json.dumps(
        {
            "code": "Ok",
            "distances": [[0] + [None if p is None else p[0] * 1000 for p in pairs]],
            "durations": [[0] + [None if p is None else p[1] * 60 for p in pairs]],
        }
    )


class Resp:
    def __init__(self, text, from_cache=False):
        self.text, self.from_cache = text, from_cache


class FakeClient:
    def __init__(self, fn):
        self.fn, self.urls = fn, []

    def get(self, url, max_age_s=None):
        self.urls.append(url)
        return self.fn(url)


@pytest.fixture
def settings(tmp_path):
    s = Settings(data_dir=tmp_path, _env_file=None)
    init_db(s.db_path)
    return s


def test_urls_use_lon_lat_and_rounding():
    u = table_url("https://x", routing.rounded(HOME), [TAMPERE])
    assert "/table/v1/driving/24.9384,60.1699;23.7610,61.4978?" in u
    assert "sources=0" in u
    assert "/route/v1/driving/24.9384,60.1699;23.7610,61.4978?" in route_url("https://x", routing.rounded(HOME), TAMPERE)


def test_log_masks_coordinates():
    logged = _safe_url_for_log(table_url("https://router.example", HOME, [TAMPERE, OULU]))
    assert "60.1" not in logged and "24.9" not in logged
    assert logged == "router.example/table/v1/driving/<coords>"


def test_parse_table_with_unroutable():
    res = parse_table(table_json([(178.9, 133.0), None]), 2)
    assert res[0] == (pytest.approx(178.9), pytest.approx(133.0))
    assert res[1] == (None, None)


def test_parse_table_rejects_errors_and_mismatch():
    with pytest.raises(RoutingError):
        parse_table('{"code":"InvalidQuery"}', 1)
    with pytest.raises(RoutingError):
        parse_table(table_json([(1, 1)]), 2)
    with pytest.raises(RoutingError):
        parse_table("<html>", 1)


def test_parse_route_flips_to_lat_lng():
    text = json.dumps(
        {"code": "Ok", "routes": [{"distance": 178912, "duration": 7980, "geometry": {"coordinates": [[24.9, 60.1], [23.7, 61.4]]}}]}
    )
    r = parse_route(text)
    assert r == {"km": 178.9, "minutes": 133, "coords": [[60.1, 24.9], [61.4, 23.7]]}
    with pytest.raises(RoutingError):
        parse_route('{"code":"NoRoute","routes":[]}')


def test_ensure_table_fetches_once_then_uses_cache(settings):
    c = FakeClient(lambda url: Resp(table_json([(178.9, 133.0), (607.0, 476.0)])))
    table, status = routing.ensure_table(settings, HOME, [TAMPERE, OULU, TAMPERE], client=c)
    assert status == "ok" and len(c.urls) == 1
    assert table[routing.key(OULU)][0] == pytest.approx(607.0)
    c2 = FakeClient(lambda url: pytest.fail("must not fetch"))
    table2, status2 = routing.ensure_table(settings, HOME, [TAMPERE, OULU], client=c2)
    assert status2 == "ok" and table2 == table


def test_ensure_table_failure_returns_unavailable(settings):
    def boom(url):
        raise FetchError("down")

    table, status = routing.ensure_table(settings, HOME, [TAMPERE], client=FakeClient(boom))
    assert table == {} and status == "unavailable"


def test_ensure_table_is_per_home(settings):
    c = FakeClient(lambda url: Resp(table_json([(10.0, 12.0)])))
    routing.ensure_table(settings, HOME, [TAMPERE], client=c)
    routing.ensure_table(settings, OULU, [TAMPERE], client=c)
    assert len(c.urls) == 2


def _row(**kw):
    return {"id": 1, "name": "T", "date_start": "2026-12-01", "date_end": "2026-12-01", "lat": TAMPERE.lat,
            "lng": TAMPERE.lng, **kw}


def test_view_uses_driving_distance_and_keeps_straight_line():
    p = DrivingProvider({routing.key(TAMPERE): (178.94, 132.6)})
    v = build_view(_row(), NOW, HOME, provider=p)
    assert (v.distance_km, v.distance_kind, v.drive_minutes) == (178.9, "driving", 133)
    assert v.straight_km == pytest.approx(160.4, abs=1.0)


def test_view_falls_back_to_straight_line_when_no_route():
    for table in ({}, {routing.key(TAMPERE): (None, None)}):
        v = build_view(_row(), NOW, HOME, provider=DrivingProvider(table))
        assert v.distance_kind == "straight_line" and v.drive_minutes is None
        assert v.distance_km == v.straight_km


def test_view_rejects_driving_shorter_than_straight_line():
    v = build_view(_row(), NOW, HOME, provider=DrivingProvider({routing.key(TAMPERE): (120.0, 90.0)}))
    assert v.distance_kind == "straight_line" and v.drive_minutes is None
