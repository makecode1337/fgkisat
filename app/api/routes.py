from __future__ import annotations

import threading
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app import settings_store
from app.config import get_settings
from app.db import last_successful_sync, latest_sync, session
from app.filters import Criteria, apply_filters, build_view, summarize_series
from app.geo import geocode, routing
from app.geo.distance import Point
from app.metrix.client import FetchError
from app.metrix.sync import STATE, add_months, run_sync, seconds_until_request_allowed

router = APIRouter(prefix="/api")

_last_manual_refresh: datetime | None = None
_refresh_lock = threading.Lock()


def _load_views(now: datetime):
    s = get_settings()
    home = settings_store.get_home_point(s.settings_file)
    with session(s.db_path) as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM competitions")]
    provider, driving_status = None, "disabled" if not s.driving_enabled else "no_home"
    if home and s.driving_enabled:
        dests = []
        for r in rows:
            if r["lat"] is not None and r["lng"] is not None:
                try:
                    dests.append(Point(r["lat"], r["lng"]))
                except ValueError:
                    pass
        table, driving_status = routing.ensure_table(s, home, dests)
        if table:
            provider = routing.DrivingProvider(table)
    _load_views.driving_status = driving_status
    return [build_view(r, now, home, provider=provider, base_url=s.metrix_base_url) for r in rows], home


@router.get("/competitions")
def competitions(
    date_from: date | None = None,
    date_to: date | None = None,
    min_days: int | None = Query(None, ge=1),
    max_days: int | None = Query(None, ge=1),
    max_km: float | None = Query(None, gt=0),
    registration: Literal["open", "not_open", "any"] = "any",
    include_hidden: bool = False,
    series: str | None = Query(None, max_length=300),
    weekends_only: bool = False,
):
    now = datetime.now(UTC)
    views, home = _load_views(now)
    crit = Criteria(
        date_from=date_from,
        date_to=date_to,
        min_days=min_days,
        max_days=max_days,
        max_km=max_km if home else None,
        registration=registration,
        include_hidden=include_hidden,
        series=series or None,
        weekends_only=weekends_only,
    )
    res = apply_filters(views, crit)
    visible = [v for v in views if not v.hidden_reason]
    parents = {
        v.name: {"id": v.id, "url": v.url}
        for v in views
        if v.hidden_reason == "series_parent"
    }
    return {
        "series": summarize_series(res.items, parents),
        "without_location": sum(1 for v in res.items if v.lat is None),
        "visible_total": len(visible),
        "count": len(res.items),
        "total": res.total_before_filters,
        "excluded_unknown": res.excluded_unknown,
        "has_home": home is not None,
        "driving_status": getattr(_load_views, "driving_status", "no_home"),
        "distance_kind": "driving" if any(v.distance_kind == "driving" for v in res.items) else "straight_line",
        "max_km_applied": crit.max_km is not None,
        "items": [v.to_dict() for v in res.items],
    }


class HomeIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    label: str | None = None


@router.get("/home")
def get_home():
    return settings_store.get_home(get_settings().settings_file)


@router.put("/home")
def put_home(h: HomeIn):
    return settings_store.set_home(get_settings().settings_file, h.lat, h.lng, h.label)


@router.delete("/home")
def delete_home():
    settings_store.clear_home(get_settings().settings_file)
    return {"ok": True}


@router.get("/geocode")
def geocode_search(q: str = Query(..., min_length=2, max_length=200)):
    try:
        return geocode.search(get_settings(), q)
    except FetchError as e:
        raise HTTPException(502, "Address search failed") from e


@router.get("/route")
def route(competition_id: int):
    """Driving route from home to a competition's venue: {km, minutes, coords: [[lat, lng], ...]}."""
    s = get_settings()
    home = settings_store.get_home_point(s.settings_file)
    if not home:
        raise HTTPException(404, "Home location not set")
    if not s.driving_enabled:
        raise HTTPException(404, "Driving routes disabled")
    with session(s.db_path) as conn:
        row = conn.execute("SELECT lat, lng FROM competitions WHERE id=?", (competition_id,)).fetchone()
    if not row or row["lat"] is None or row["lng"] is None:
        raise HTTPException(404, "Competition has no known location")
    try:
        return routing.get_route(s, home, Point(row["lat"], row["lng"]))
    except (routing.RoutingError, ValueError) as e:
        raise HTTPException(502, "Route not available") from e


@router.get("/status")
def status():
    s = get_settings()
    with session(s.db_path) as conn:
        ok = last_successful_sync(conn)
        last = latest_sync(conn)
    today = date.today()
    return {
        "last_success_at": ok["finished_at"] if ok else None,
        "without_coordinates": ok["without_coordinates"] if ok else None,
        "last_run": dict(last) if last else None,
        "sync": STATE.snapshot(),
        "window": {"from": today.isoformat(), "to": add_months(today, s.window_months).isoformat()},
        "sync_interval_hours": s.sync_interval_hours,
        "manual_refresh_cooldown_s": s.manual_refresh_cooldown_s,
    }


@router.post("/refresh", status_code=202)
def refresh():
    """Start a sync now, unless one ran recently: each sync is a request to the Metrix API."""
    global _last_manual_refresh
    s = get_settings()
    with _refresh_lock:
        if STATE.running:
            return {"started": False, "reason": "already_running"}
        now = datetime.now(UTC)
        with session(s.db_path) as conn:
            wait = seconds_until_request_allowed(conn, now, s.manual_refresh_cooldown_s)
        # A click right after another is refused even before that run is in the database.
        if _last_manual_refresh is not None:
            since_click = (now - _last_manual_refresh).total_seconds()
            wait = max(wait, int(s.manual_refresh_cooldown_s - since_click))
        if wait > 0:
            return {"started": False, "reason": "cooldown", "retry_after_s": wait}
        _last_manual_refresh = now
    threading.Thread(
        target=run_sync, args=(s,), kwargs={"min_interval_s": s.manual_refresh_cooldown_s},
        daemon=True, name="manual-sync",
    ).start()
    return {"started": True}
