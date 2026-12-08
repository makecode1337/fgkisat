"""Refresh orchestration: one call to the Metrix competitions API, then venue locations.

Requests per run:
  1    competitions API (app.metrix.api): every public competition in the window
  0-1  course registry (api.php?content=courses_list, cached 24 h): course coordinates,
       only when some competition still lacks a location
  Nominatim (its own client, cached 30 days) only for venues the registry cannot place

If the fetch fails or the response looks wrong, the database is not touched: the
previous data stays and so does the published site.

Metrix allows one request every few hours. run_sync enforces the interval itself, counting
failed runs too, so no caller (scheduler, "Päivitä", the export job, a re-run workflow) can
send requests more often.
"""

from __future__ import annotations

import json
import logging
import math
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.config import Settings
from app.db import last_request_run, session
from app.geo import geocode
from app.metrix import api
from app.metrix.api import ApiCompetition
from app.metrix.client import CachingClient, FetchError
from app.metrix.locate import IGNORED_VENUES, CourseRegistry, norm, resolve
from app.metrix.parsers import ParseError

log = logging.getLogger(__name__)

METRIX_TZ = ZoneInfo("Europe/Helsinki")  # Finnish competitions are dated in Helsinki time
COURSES_MAX_AGE_S = 24 * 3600  # Metrix allows the course registry once a day, failed attempts included
# A parent whose competitions (itself and everything below it) span more than this many
# days is a series: it is hidden and its events are listed. Otherwise it is one event,
# shown as a whole, and its rounds are hidden.
SERIES_MIN_SPAN_DAYS = 7
# Refuse a response with less than half of the competitions already stored for the same
# days (a partial answer would otherwise wipe the site). Below this many stored rows the
# comparison means nothing.
MIN_ROWS_FOR_DROP_CHECK = 20


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y += d.year
    m += 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    raise ValueError("unreachable")


@dataclass
class SyncState:
    running: bool = False
    phase: str = ""
    done: int = 0
    total: int = 0
    started_at: datetime | None = None
    last_error: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def snapshot(self) -> dict:
        return {
            "running": self.running,
            "phase": self.phase,
            "done": self.done,
            "total": self.total,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "last_error": self.last_error,
        }


STATE = SyncState()


def courses_url(s: Settings) -> str:
    """Metrix's course registry. Needs no Integration code, so it may be cached on disk."""
    return f"{s.metrix_base_url}/api.php?content=courses_list&country_code={s.country_code}"


# ------------------------------------------------------------------ hierarchy


class _Tree:
    """Competitions linked by parent id, limited to rows present in the database."""

    def __init__(self, conn) -> None:
        self.rows = {r["id"]: r for r in conn.execute("SELECT id, parent_id, date_start, date_end FROM competitions")}
        self.children: dict[int, list[int]] = defaultdict(list)
        for r in self.rows.values():
            p = r["parent_id"]
            if p is not None and p != r["id"] and p in self.rows:
                self.children[p].append(r["id"])

    def roots(self) -> list[int]:
        return [cid for cid, r in self.rows.items() if r["parent_id"] not in self.rows or r["parent_id"] == cid]

    def subtree(self, cid: int) -> list[int]:
        """cid and everything below it (cycle-safe)."""
        out, stack, seen = [], [cid], set()
        while stack:
            c = stack.pop()
            if c in seen:
                continue
            seen.add(c)
            out.append(c)
            stack.extend(self.children.get(c, ()))
        return out

    def span(self, cid: int) -> tuple[date, date]:
        """First and last day of cid and everything below it."""
        days = []
        for c in self.subtree(cid):
            r = self.rows[c]
            start = date.fromisoformat(r["date_start"])
            days += [start, date.fromisoformat(r["date_end"]) if r["date_end"] else start]
        return min(days), max(days)


def compute_hidden(conn) -> None:
    """Hide series parents (their events are listed) and the rounds of single events.

    Walks down from the top-level rows. A parent whose subtree spans more than
    SERIES_MIN_SPAN_DAYS is a series: hidden, and each child is judged in turn.
    Otherwise it is one event split into rounds: shown, and everything below it hidden.
    A child whose parent is not in the database is shown as it is.
    """
    tree = _Tree(conn)
    hidden: dict[int, str] = {}
    stack, seen = tree.roots(), set()
    while stack:
        cid = stack.pop()
        if cid in seen:
            continue
        seen.add(cid)
        kids = tree.children.get(cid)
        if not kids:
            continue
        first, last = tree.span(cid)
        if (last - first).days > SERIES_MIN_SPAN_DAYS:
            hidden[cid] = "series_parent"
            stack.extend(kids)
        else:
            for c in tree.subtree(cid)[1:]:
                hidden[c] = "round_of_parent"
    conn.execute("UPDATE competitions SET hidden_reason=NULL")
    conn.executemany("UPDATE competitions SET hidden_reason=? WHERE id=?", [(v, k) for k, v in hidden.items()])


def drop_finished(conn, today: date) -> int:
    """Delete competitions that ended before today.

    A row stays while anything below it is still to come, so an ongoing event keeps its
    parent (and its remaining rounds stay recognisable as rounds).
    """
    tree = _Tree(conn)
    gone = [(cid,) for cid in tree.rows if tree.span(cid)[1] < today]
    conn.executemany("DELETE FROM competitions WHERE id=?", gone)
    return len(gone)


# ------------------------------------------------------------------ storing

UPSERT = """
INSERT INTO competitions (id, parent_id, name, parent_name, date_start, date_end, start_time, course_id,
    course_name, comment, reg_start, reg_end, registered_players, pdga_tier, seen_run, warnings_json)
VALUES (:id, :parent_id, :name, :parent_name, :date_start, :date_end, :start_time, :course_id,
    :course_name, :comment, :reg_start, :reg_end, :registered_players, :pdga_tier, :seen_run, :warnings_json)
ON CONFLICT(id) DO UPDATE SET
    -- A competition that moved to another course loses its location; it is resolved again.
    lat = CASE WHEN competitions.course_id IS excluded.course_id
               AND competitions.course_name IS excluded.course_name THEN competitions.lat END,
    lng = CASE WHEN competitions.course_id IS excluded.course_id
               AND competitions.course_name IS excluded.course_name THEN competitions.lng END,
    location_source = CASE WHEN competitions.course_id IS excluded.course_id
               AND competitions.course_name IS excluded.course_name THEN competitions.location_source END,
    location_note = CASE WHEN competitions.course_id IS excluded.course_id
               AND competitions.course_name IS excluded.course_name THEN competitions.location_note END,
    parent_id = excluded.parent_id, name = excluded.name, parent_name = excluded.parent_name,
    date_start = excluded.date_start, date_end = excluded.date_end, start_time = excluded.start_time,
    course_id = excluded.course_id, course_name = excluded.course_name, comment = excluded.comment,
    reg_start = excluded.reg_start, reg_end = excluded.reg_end,
    registered_players = excluded.registered_players, pdga_tier = excluded.pdga_tier,
    seen_run = excluded.seen_run, warnings_json = excluded.warnings_json
"""


def _row(c: ApiCompetition, run_id: int, store_comment: bool = True) -> dict:
    return {
        "id": c.id,
        "parent_id": c.parent_id,
        "name": c.name,
        "parent_name": c.parent_name,
        "date_start": c.date_start.isoformat(),
        "date_end": c.date_end.isoformat(),
        "start_time": c.start_time,
        "course_id": c.course_id,
        "course_name": c.course_name or None,
        "comment": (c.comment or None) if store_comment else None,
        "reg_start": c.reg_start,
        "reg_end": c.reg_end,
        "registered_players": c.registered_players,
        "pdga_tier": c.pdga_tier,
        "seen_run": run_id,
        "warnings_json": json.dumps(list(c.warnings), ensure_ascii=False) if c.warnings else None,
    }


def _check_count(conn, comps: list[ApiCompetition], today: date, last_day: date) -> None:
    """Refuse a response that has lost most of the competitions stored for the same days."""
    before = conn.execute(
        "SELECT COUNT(*) FROM competitions WHERE date_start BETWEEN ? AND ?",
        (today.isoformat(), last_day.isoformat()),
    ).fetchone()[0]
    now = sum(1 for c in comps if today <= c.date_start <= last_day)
    if before >= MIN_ROWS_FOR_DROP_CHECK and now * 2 < before:
        raise FetchError(f"competition count dropped from {before} to {now}; keeping previous data")


# ------------------------------------------------------------------ locations


def resolve_locations(client: CachingClient, settings: Settings) -> int:
    """Fill lat/lng for competitions without a location. Returns how many were placed.

    Rows keep a location until their course changes. Rows still without one are tried
    again on each run; repeated Nominatim queries come from its disk cache. Without the
    course registry nothing is placed: a Nominatim lookup would lack the course's exact
    coordinates and the city the query needs, and its answer would be kept.
    """
    with session(settings.db_path) as conn:
        rows = conn.execute("SELECT id, course_id, course_name FROM competitions WHERE lat IS NULL").fetchall()
    todo = [r for r in rows if r["course_id"] is not None or norm(r["course_name"]) not in IGNORED_VENUES]
    if not todo:
        return 0
    try:
        resp = client.get(
            courses_url(settings), COURSES_MAX_AGE_S, retry_after_s=COURSES_MAX_AGE_S, validate=CourseRegistry.from_json
        )
        registry = CourseRegistry.from_json(resp.text)
    except (FetchError, ValueError) as e:
        log.warning("Course registry unavailable, no locations this run: %s", e)
        return 0

    # The first failed Nominatim request stops the lookups for this run: during an outage
    # each further query would wait for its own timeout, or press on after a refusal, and a
    # run must fit in the CI time limit. Rows left without a location are tried on the next.
    nominatim_failed = False

    def nominatim(q: str) -> list[dict]:
        nonlocal nominatim_failed
        if nominatim_failed:
            return []
        try:
            return geocode.search_venue(settings, q)
        except FetchError as e:
            log.warning("Nominatim lookups stopped for this run: %s", e)
            nominatim_failed = True
            return []
        except ValueError:
            return []

    found: dict[tuple, object] = {}
    updates = []
    for r in todo:
        key = (r["course_id"], r["course_name"] or "")
        if key not in found:
            found[key] = resolve(r["course_name"] or "", registry, nominatim, course_id=r["course_id"])
        loc = found[key]
        if loc is not None:
            updates.append((loc.lat, loc.lng, loc.source, loc.note, r["id"]))
    with session(settings.db_path) as conn:
        conn.executemany(
            "UPDATE competitions SET lat=?, lng=?, location_source=?, location_note=? WHERE id=? AND lat IS NULL",
            updates,
        )
    return len(updates)


# ------------------------------------------------------------------ run


def _sync(client: CachingClient, settings: Settings, now: datetime, run_id: int) -> dict:
    today = now.astimezone(METRIX_TZ).date()
    last_day = add_months(today, settings.window_months)
    result = api.fetch_competitions(client, settings, today - timedelta(days=api.LOOKBACK_DAYS), last_day)
    comps = result.competitions
    if not comps:
        raise FetchError("the competitions API listed no public competitions; keeping previous data")

    STATE.phase = "store"
    with session(settings.db_path) as conn:  # one transaction: readers never see a half-done update
        _check_count(conn, comps, today, last_day)
        conn.executemany(UPSERT, [_row(c, run_id, settings.store_comments) for c in comps])
        # Gone from the response: deleted, made private or moved out of the window.
        conn.execute("DELETE FROM competitions WHERE seen_run IS NOT ?", (run_id,))
        drop_finished(conn, today)
        compute_hidden(conn)

    STATE.phase = "locations"
    resolve_locations(client, settings)

    with session(settings.db_path) as conn:
        stored = conn.execute("SELECT COUNT(*) FROM competitions").fetchone()[0]
        visible = conn.execute(
            "SELECT location_source, COUNT(*) FROM competitions WHERE hidden_reason IS NULL GROUP BY location_source"
        ).fetchall()
        hidden = conn.execute("SELECT COUNT(*) FROM competitions WHERE hidden_reason IS NOT NULL").fetchone()[0]
    by_source = Counter({(r[0] or "none"): r[1] for r in visible})
    return {
        "competitions": stored,
        "public": len(comps),
        "dropped_not_public": result.dropped_not_public,
        "skipped_invalid": result.skipped_invalid,
        "hidden": hidden,
        "visible_by_location": dict(by_source),
        "without_coordinates": by_source["none"],
    }


def seconds_until_request_allowed(conn, now: datetime, min_interval_s: float) -> int:
    """Seconds until the next request to Metrix is allowed; 0 when it is allowed now.

    Counted from the start of the latest run that may have sent a request, whether it
    succeeded or not.
    """
    last = last_request_run(conn)
    if last is None:
        return 0
    elapsed = (now - datetime.fromisoformat(last["started_at"])).total_seconds()
    return max(0, math.ceil(min_interval_s - elapsed))


def run_sync(
    settings: Settings,
    now: datetime | None = None,
    client: CachingClient | None = None,
    min_interval_s: float | None = None,
) -> dict:
    """Run one refresh. Returns a summary dict. Thread-safe via STATE.lock.

    Nothing is sent, and {"status": "too_soon"} is returned, when a request went to Metrix
    less than `min_interval_s` ago (default: sync_interval_hours; the "Päivitä" button passes
    its own cooldown). `client` is for tests; a client passed in is not closed here.
    """
    if not STATE.lock.acquire(blocking=False):
        return {"status": "already_running"}
    own_client = None
    # Every way out from here releases the lock, a failing database or client included;
    # otherwise every later run would answer "already_running" until a restart.
    try:
        now = now or datetime.now(UTC)
        interval = settings.sync_interval_hours * 3600 if min_interval_s is None else min_interval_s
        with session(settings.db_path) as conn:
            wait = seconds_until_request_allowed(conn, now, interval)
        if wait > 0:
            log.info("No request to Metrix: the previous one was less than %.1f h ago; next allowed in %d min",
                     interval / 3600, math.ceil(wait / 60))
            return {"status": "too_soon", "retry_after_s": wait}
        STATE.running, STATE.started_at, STATE.last_error = True, now, None
        STATE.phase, STATE.done, STATE.total = "fetch", 0, 0
        if client is None:
            client = own_client = CachingClient(
                settings.cache_dir, settings.http_user_agent, settings.min_request_interval_s
            )
        return _recorded_run(settings, now, client)
    finally:
        if own_client is not None:
            own_client.close()
        STATE.running, STATE.phase = False, ""
        STATE.lock.release()


def _recorded_run(settings: Settings, now: datetime, client: CachingClient) -> dict:
    """One sync, recorded in sync_runs. Errors from Metrix are returned, not raised."""
    requests_before = client.requests_made
    secret = settings.metrix_integration_code.get_secret_value() if settings.metrix_integration_code else None
    db = settings.db_path

    def requests() -> int:
        return client.requests_made - requests_before

    def finish(status: str, **cols) -> None:
        cols = {"finished_at": datetime.now(UTC).isoformat(), "status": status, "requests_made": requests(), **cols}
        with session(db) as conn:
            conn.execute(f"UPDATE sync_runs SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", (*cols.values(), run_id))

    def failed(message: str) -> str:
        message = api.redact(message, secret)[:500]
        STATE.last_error = message
        log.error("Sync failed: %s", message)
        finish("error", error=message)
        return message

    with session(db) as conn:
        run_id = conn.execute(
            "INSERT INTO sync_runs(started_at, status) VALUES (?, 'running')", (now.isoformat(),)
        ).lastrowid
    try:
        summary = _sync(client, settings, now, run_id)
        finish("ok", competitions=summary["competitions"], without_coordinates=summary["without_coordinates"])
        log.info(
            "Sync ok: %d public competitions (%d not public dropped, %d without ID or date skipped), "
            "%d stored, %d hidden; visible by location source %s; %d requests to Metrix",
            summary["public"], summary["dropped_not_public"], summary["skipped_invalid"], summary["competitions"],
            summary["hidden"], summary["visible_by_location"], requests(),
        )
        return {"status": "ok", **summary, "requests": requests()}
    except (FetchError, ParseError) as e:
        return {"status": "error", "error": failed(str(e))}
    except Exception as e:
        failed(f"{type(e).__name__}: {e}")
        raise
