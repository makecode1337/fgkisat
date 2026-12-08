"""Disc Golf Metrix competitions API: the only module that knows its request and response format.

Metrix allows one call to `api.php?content=competitions` every few hours with the site
owner's personal Integration code (their reply of 2026-12-01). The code must never reach
the published site, a log, the HTTP cache or the database, so:

- the request goes through `CachingClient.get_uncached` (no disk cache, no query string in
  errors or logs), and
- every error message raised from here passes through `redact`.

The response also lists competitions that are not public ("link-only"). Those are dropped
here, before anything is stored, and only their count is reported.

Metrix plans a better-structured API for the 2027 season. When it arrives, this module is
the one to rewrite; the rest of the app only sees `ApiCompetition`.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import Settings
from app.metrix.client import CachingClient, FetchError
from app.metrix.parsers import ParseError, clean_text, split_series_name

log = logging.getLogger(__name__)

# Also fetch a week back, so the parent of an ongoing event (rounds today, started earlier)
# is present and its rounds are recognised as rounds.
LOOKBACK_DAYS = 7
MAX_RANGE_DAYS = 365  # longest period one request may cover
PUBLIC = "public"

# Offsets in use run from UTC-12 to UTC+14: a clock time whose zone is not known lies
# between that time at these two offsets.
EARLIEST_OFFSET = timezone(timedelta(hours=14))
LATEST_OFFSET = timezone(timedelta(hours=-12))
UNKNOWN_BOUND = "../.."  # a registration bound Metrix gives but whose date cannot be read

# A missing key means the response format changed: the fetch fails and the previous data stays.
REQUIRED_KEYS = frozenset({
    "ID", "ParentID", "Name", "Date", "Time", "TourDateStart", "TourDateEnd", "Comment",
    "CourseName", "CourseID", "PlayersCount", "PdgaType", "Visibility",
    "RegistrationStartDate", "RegistrationStartTime", "RegistrationEndDate", "RegistrationEndTime",
    "RegistrationTimezone",
})

_TIME_RE = re.compile(r"(\d{2}):(\d{2})(?::(\d{2}))?")


@dataclass(frozen=True)
class ApiCompetition:
    id: int
    parent_id: int | None
    name: str
    parent_name: str | None
    date_start: date
    date_end: date
    start_time: str | None  # "HH:MM"
    comment: str
    course_name: str
    course_id: int | None
    registered_players: int | None
    pdga_tier: str | None
    # ISO 8601 text: exact, or "earliest/latest" when Metrix gives it only roughly
    # (see _registration_bound). None: Metrix gives no such bound.
    reg_start: str | None
    reg_end: str | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ApiResult:
    competitions: list[ApiCompetition]
    total_rows: int  # rows in the response, public or not
    dropped_not_public: int
    skipped_invalid: int = 0  # public rows without a usable ID or date


def redact(text: str, secret: str | None) -> str:
    """Replace every occurrence of `secret` (plain or URL-encoded) with ***."""
    if not secret:
        return text
    for s in {secret, quote(secret, safe="")}:
        text = text.replace(s, "***")
    return text


def _int(v) -> int | None:
    s = str(v).strip() if v is not None else ""
    # isdigit() alone accepts characters such as "²" that int() rejects.
    return int(s) if s.isascii() and s.isdigit() else None


def _date(v) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return None


def _time(v) -> time | None:
    m = _TIME_RE.fullmatch(str(v).strip()) if v else None
    if not m:
        return None
    try:
        return time(int(m[1]), int(m[2]), int(m[3] or 0))
    except ValueError:
        return None


def _zone(name: str, warnings: list[str]) -> ZoneInfo | None:
    if not name:
        warnings.append("registration time zone missing")
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        warnings.append(f"unknown registration time zone {name!r}")
        return None


def _registration_bound(day, clock, zone_name: str, label: str, warnings: list[str]) -> str | None:
    """One end of the registration window as ISO 8601 text, or None when Metrix gives none.

    Nothing is assumed. With a date, a time and a known zone the bound is exact,
    "2027-04-15T18:00:00+03:00". Otherwise it is the interval it certainly lies in,
    "earliest/latest": without a (readable) time the whole day, without a (known) zone the
    same clock time at every offset in use, and without a readable date nothing ("../..").
    The registration status stays unknown while the interval leaves it open.
    """
    if not day:
        return None
    d = _date(day)
    if d is None:
        warnings.append(f"invalid registration {label} date")
        return UNKNOWN_BOUND
    t = _time(clock)
    if t is None and clock:
        warnings.append(f"invalid registration {label} time")
    zone = _zone(zone_name, warnings)
    first = datetime.combine(d, t or time(0, 0), tzinfo=zone or EARLIEST_OFFSET)
    last = datetime.combine(d, t or time(23, 59, 59), tzinfo=zone or LATEST_OFFSET)
    return first.isoformat() if first == last else f"{first.isoformat()}/{last.isoformat()}"


def _competition(row: dict) -> ApiCompetition | None:
    """One public row, or None when it has no usable ID or date."""
    cid = _int(row["ID"])
    day = _date(row["Date"])
    if cid is None or day is None:
        return None
    warnings: list[str] = []
    name = clean_text(row["Name"])
    start = _date(row["TourDateStart"]) or day
    end = _date(row["TourDateEnd"]) or start
    if end < start:
        warnings.append("end date before start date")
        end = start
    clock = _time(row["Time"])
    zone_name = clean_text(row["RegistrationTimezone"])
    return ApiCompetition(
        id=cid,
        parent_id=_int(row["ParentID"]),
        name=name,
        parent_name=split_series_name(name)[0],
        date_start=start,
        date_end=end,
        start_time=clock.strftime("%H:%M") if clock else None,
        comment=clean_text(row["Comment"]),
        course_name=clean_text(row["CourseName"]),
        course_id=_int(row["CourseID"]),
        registered_players=_int(row["PlayersCount"]),
        pdga_tier=clean_text(row["PdgaType"]) or None,
        reg_start=_registration_bound(
            row["RegistrationStartDate"], row["RegistrationStartTime"], zone_name, "start", warnings
        ),
        reg_end=_registration_bound(row["RegistrationEndDate"], row["RegistrationEndTime"], zone_name, "end", warnings),
        warnings=tuple(dict.fromkeys(warnings)),  # both ends may report the same problem
    )


def parse_competitions(text: str, secret: str | None = None) -> ApiResult:
    """Parse a competitions response, keeping public rows only.

    Raises FetchError when Metrix reports an error and ParseError when the response does
    not have the expected shape. `secret` is removed from any message Metrix sends back.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ParseError(f"competitions API response is not JSON ({e.msg} at {e.pos})") from None
    if not isinstance(data, dict):
        raise ParseError("competitions API response is not an object")

    errors = data.get("Errors") or []
    if isinstance(errors, str):
        errors = [errors]
    if errors:
        raise FetchError(redact("Metrix API error: " + "; ".join(str(e) for e in errors), secret))

    rows = data.get("Competitions")
    if not isinstance(rows, list):
        raise ParseError("competitions API response has no Competitions list")

    out: list[ApiCompetition] = []
    dropped = skipped = 0
    for row in rows:
        if not isinstance(row, dict):
            raise ParseError("competitions API row is not an object")
        missing = REQUIRED_KEYS - row.keys()
        if missing:
            raise ParseError("competitions API row is missing keys: " + ", ".join(sorted(missing)))
        # Only competitions Metrix lists publicly. Nothing about the others is kept or logged.
        if row["Visibility"] != PUBLIC:
            dropped += 1
            continue
        c = _competition(row)
        if c is None:
            skipped += 1
            continue
        out.append(c)
    if skipped:
        log.warning("Skipped %d public competitions without a usable ID or date", skipped)
    return ApiResult(competitions=out, total_rows=len(rows), dropped_not_public=dropped, skipped_invalid=skipped)


def fetch_competitions(client: CachingClient, settings: Settings, d1: date, d2: date) -> ApiResult:
    """One request for Finnish competitions dated d1..d2 (inclusive)."""
    secret = settings.metrix_integration_code.get_secret_value().strip() if settings.metrix_integration_code else ""
    if not secret:
        raise FetchError("METRIX_INTEGRATION_CODE is not set")
    if d2 < d1 or (d2 - d1).days > MAX_RANGE_DAYS:
        raise ValueError(f"date range {d1}..{d2} is not within {MAX_RANGE_DAYS} days")
    params = {
        "content": "competitions",
        "code": secret,
        "date1": d1.isoformat(),
        "date2": d2.isoformat(),
        "country_code": settings.country_code,
    }
    failure: Exception | None = None
    try:
        return parse_competitions(client.get_uncached(f"{settings.metrix_base_url}/api.php", params), secret)
    except (FetchError, ParseError) as e:
        failure = e
    # Re-raised outside the except block with a scrubbed message: no chained original.
    raise type(failure)(redact(str(failure), secret))
