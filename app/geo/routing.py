"""Driving distance, duration and route geometry via an OSRM server.

Privacy: requests contain the home coordinates (rounded to 4 decimals, ~11 m) and
venue coordinates. Set DRIVING_ENABLED=false to never send them; the app then uses
straight-line distance only.

Usage is kept light for the public demo server: one `table` request covers all
venues for a home location (results cached in SQLite for 60 days), and `route`
geometry is fetched only when a competition is opened (cached on disk for 30 days).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.db import session
from app.geo.distance import Point
from app.metrix.client import CachingClient, FetchError

log = logging.getLogger(__name__)

TABLE_CHUNK = 90  # destinations per table request (OSRM default limit is 100 coordinates)
TABLE_TTL = timedelta(days=60)
ROUTE_MAX_AGE_S = 30 * 24 * 3600
FAILURE_COOLDOWN_S = 300

_client: CachingClient | None = None
_lock = threading.Lock()
_last_failure = 0.0


class RoutingError(RuntimeError):
    pass


def key(p: Point) -> str:
    return f"{p.lat:.4f},{p.lng:.4f}"


def rounded(p: Point) -> Point:
    return Point(round(p.lat, 4), round(p.lng, 4))


def _coord(p: Point) -> str:
    return f"{p.lng:.4f},{p.lat:.4f}"  # OSRM order is lon,lat


def table_url(base: str, home: Point, dests: list[Point]) -> str:
    coords = ";".join([_coord(home)] + [_coord(d) for d in dests])
    return f"{base}/table/v1/driving/{coords}?sources=0&annotations=distance,duration"


def route_url(base: str, home: Point, dest: Point) -> str:
    return f"{base}/route/v1/driving/{_coord(home)};{_coord(dest)}?overview=simplified&geometries=geojson"


def parse_table(text: str, n_dests: int) -> list[tuple[float | None, float | None]]:
    """Return [(km, minutes)] per destination; (None, None) where OSRM found no route."""
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise RoutingError("table response is not JSON") from e
    if not isinstance(d, dict) or d.get("code") != "Ok":
        raise RoutingError(f"table response code: {d.get('code') if isinstance(d, dict) else '?'}")
    try:
        dist, dur = d["distances"][0][1:], d["durations"][0][1:]
    except (KeyError, IndexError, TypeError) as e:
        raise RoutingError("table response has unexpected shape") from e
    if len(dist) != n_dests or len(dur) != n_dests:
        raise RoutingError("table response size mismatch")
    out = []
    for m, s in zip(dist, dur):
        if m is None or s is None:
            out.append((None, None))
        else:
            out.append((m / 1000.0, s / 60.0))
    return out


def parse_route(text: str) -> dict:
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise RoutingError("route response is not JSON") from e
    if not isinstance(d, dict) or d.get("code") != "Ok" or not d.get("routes"):
        raise RoutingError(f"route response code: {d.get('code') if isinstance(d, dict) else '?'}")
    r = d["routes"][0]
    try:
        coords = [[lat, lng] for lng, lat in r["geometry"]["coordinates"]]
        return {"km": round(r["distance"] / 1000.0, 1), "minutes": round(r["duration"] / 60.0), "coords": coords}
    except (KeyError, TypeError, ValueError) as e:
        raise RoutingError("route response has unexpected shape") from e


class DrivingProvider:
    """DistanceProvider backed by a precomputed {dest_key: (km, minutes)} table."""

    kind = "driving"

    def __init__(self, table: dict[str, tuple[float | None, float | None]]) -> None:
        self.table = table

    def distance_km(self, origin: Point, dest: Point) -> float | None:
        return self.table.get(key(dest), (None, None))[0]

    def duration_min(self, origin: Point, dest: Point) -> float | None:
        return self.table.get(key(dest), (None, None))[1]


def _get_client(s: Settings) -> CachingClient:
    global _client
    if _client is None:
        _client = CachingClient(s.cache_dir, s.http_user_agent, s.min_request_interval_s, timeout=15.0)
    return _client


def load_cached_table(s: Settings, home: Point, now: datetime) -> dict[str, tuple[float | None, float | None]]:
    cutoff = (now - TABLE_TTL).isoformat()
    with session(s.db_path) as conn:
        rows = conn.execute(
            "SELECT dest_key, km, minutes FROM drive_cache WHERE home_key=? AND fetched_at>=?",
            (key(home), cutoff),
        ).fetchall()
    return {r["dest_key"]: (r["km"], r["minutes"]) for r in rows}


def ensure_table(
    s: Settings, home: Point, dests: list[Point], client: CachingClient | None = None
) -> tuple[dict[str, tuple[float | None, float | None]], str]:
    """Return (table, status). status: ok | partial | unavailable.

    Missing destinations are fetched from OSRM; on failure the cached part is returned
    and further attempts are paused for FAILURE_COOLDOWN_S.
    """
    global _last_failure
    home = rounded(home)
    now = datetime.now(UTC)
    with _lock:
        table = load_cached_table(s, home, now)
        missing: dict[str, Point] = {}
        for d in dests:
            k = key(d)
            if k not in table and k not in missing:
                missing[k] = rounded(d)
        if not missing:
            return table, "ok"
        if time.monotonic() - _last_failure < FAILURE_COOLDOWN_S and client is None:
            return table, "partial" if table else "unavailable"

        client = client or _get_client(s)
        items = list(missing.items())
        try:
            for i in range(0, len(items), TABLE_CHUNK):
                chunk = items[i : i + TABLE_CHUNK]
                resp = client.get(table_url(s.osrm_base_url, home, [p for _, p in chunk]), None)
                if resp.from_cache:
                    raise RoutingError("routing server unreachable")
                results = parse_table(resp.text, len(chunk))
                with session(s.db_path) as conn:
                    conn.executemany(
                        "INSERT OR REPLACE INTO drive_cache(home_key, dest_key, km, minutes, fetched_at) "
                        "VALUES (?,?,?,?,?)",
                        [(key(home), k, km, mins, now.isoformat()) for (k, _), (km, mins) in zip(chunk, results)],
                    )
                for (k, _), res in zip(chunk, results):
                    table[k] = res
            log.info("Driving table updated: %d new destinations", len(items))
            return table, "ok"
        except (FetchError, RoutingError) as e:
            _last_failure = time.monotonic()
            log.warning("Driving distances unavailable: %s", e)
            return table, "partial" if table else "unavailable"


def get_route(s: Settings, home: Point, dest: Point, client: CachingClient | None = None) -> dict:
    client = client or _get_client(s)
    try:
        resp = client.get(route_url(s.osrm_base_url, rounded(home), rounded(dest)), ROUTE_MAX_AGE_S)
    except FetchError as e:
        raise RoutingError(str(e)) from e
    return parse_route(resp.text)
