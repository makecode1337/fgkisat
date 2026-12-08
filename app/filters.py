"""Turn DB rows into view objects and apply user filters.

Principle: never guess. A narrowing filter only keeps competitions whose value is
*known* to match; competitions dropped because a value is unknown are counted in
`FilterResult.excluded_unknown` so the UI can say so.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from app.geo.distance import DistanceProvider, HaversineProvider, Point, haversine_km, valid_coordinates

# Rough bounding box of Finland incl. Åland; used only to flag suspicious coordinates.
FINLAND_BBOX = (59.3, 70.2, 19.0, 31.7)  # lat_min, lat_max, lng_min, lng_max

# "unknown": Metrix has no registration period for the competition, or the status cannot be
# told right now because a bound is known only roughly (e.g. a day without a time).
RegStatus = Literal["open", "not_yet_open", "closed", "unknown"]
RegFilter = Literal["open", "not_open", "any"]


@dataclass
class CompetitionView:
    id: int
    name: str
    parent_name: str | None
    date_start: str
    date_end: str | None
    start_time: str | None
    duration_days: int | None
    course_name: str | None
    lat: float | None
    lng: float | None
    location_source: str | None
    location_note: str | None
    comment: str | None
    registration_status: RegStatus
    reg_start: str | None
    reg_end: str | None
    registered_players: int | None
    pdga_tier: str | None
    hidden_reason: str | None
    coords_suspicious: bool
    distance_km: float | None  # driving km when available, else straight-line
    distance_kind: str | None  # driving | straight_line
    drive_minutes: int | None
    straight_km: float | None
    warnings: list[str]
    url: str

    def to_dict(self) -> dict:
        return asdict(self)


def bound_range(bound: str) -> tuple[datetime | None, datetime | None]:
    """Earliest and latest moment of a registration bound; None for an open end.

    A bound is exact ("2027-04-15T18:00:00+03:00") or the interval it certainly lies in
    ("earliest/latest", ".." for an open end), as app.metrix.api writes it.
    """
    first, slash, last = bound.partition("/")
    if not slash:
        last = first
    return (
        None if first == ".." else datetime.fromisoformat(first),
        None if last == ".." else datetime.fromisoformat(last),
    )


def registration_status(row: dict, now: datetime) -> RegStatus:
    start, end = row.get("reg_start"), row.get("reg_end")
    if not start and not end:
        return "unknown"
    s_first, s_last = bound_range(start) if start else (None, None)
    e_first, e_last = bound_range(end) if end else (None, None)
    if s_first is not None and now < s_first:
        return "not_yet_open"
    if e_last is not None and now > e_last:
        return "closed"
    # Metrix omits a bound when it is not restricted (e.g. only an end time). A bound known
    # only roughly says nothing while `now` is within its interval.
    opened = not start or (s_last is not None and now >= s_last)
    still_open = not end or (e_first is not None and now <= e_first)
    return "open" if opened and still_open else "unknown"


def duration_days(row: dict) -> int | None:
    if not row.get("date_start") or not row.get("date_end"):
        return None
    d1, d2 = date.fromisoformat(row["date_start"]), date.fromisoformat(row["date_end"])
    if d2 < d1:
        return None
    return (d2 - d1).days + 1


def _point(row: dict) -> Point | None:
    """The row's coordinates, or None when they are unknown or off the globe (a typing error
    in the source can store e.g. 6123456): then the distance is unknown, as in core.js."""
    lat, lng = row.get("lat"), row.get("lng")
    if lat is None or lng is None or not valid_coordinates(lat, lng):
        return None
    return Point(lat, lng)


def build_view(
    row: dict,
    now: datetime,
    home: Point | None,
    provider: DistanceProvider | None = None,
    base_url: str = "https://discgolfmetrix.com",
) -> CompetitionView:
    provider = provider or HaversineProvider()
    dist = straight = drive_min = kind = None
    dest = _point(row) if home else None
    if dest is not None:
        straight = haversine_km(home, dest)
        dist, kind = provider.distance_km(home, dest), provider.kind
        duration = getattr(provider, "duration_min", None)
        drive_min = duration(home, dest) if duration else None
        # A drive can't be shorter than the straight line; such answers come from the
        # router snapping far-away points (e.g. bad coordinates overseas) and are discarded.
        if dist is not None and kind == "driving" and dist < straight * 0.95 - 1:
            dist = None
        if dist is None:  # provider has no answer (e.g. no drivable route): fall back
            dist, kind, drive_min = straight, "straight_line", None

    lat, lng = row.get("lat"), row.get("lng")
    suspicious = lat is not None and lng is not None and not (
        FINLAND_BBOX[0] <= lat <= FINLAND_BBOX[1] and FINLAND_BBOX[2] <= lng <= FINLAND_BBOX[3]
    )
    return CompetitionView(
        id=row["id"],
        name=row["name"],
        parent_name=row.get("parent_name"),
        date_start=row["date_start"],
        date_end=row.get("date_end"),
        start_time=row.get("start_time"),
        duration_days=duration_days(row),
        course_name=row.get("course_name"),
        lat=row.get("lat"),
        lng=row.get("lng"),
        location_source=row.get("location_source") if row.get("lat") is not None else None,
        location_note=row.get("location_note"),
        comment=row.get("comment"),
        registration_status=registration_status(row, now),
        reg_start=row.get("reg_start"),
        reg_end=row.get("reg_end"),
        registered_players=row.get("registered_players"),
        pdga_tier=row.get("pdga_tier"),
        hidden_reason=row.get("hidden_reason"),
        coords_suspicious=suspicious,
        distance_km=round(dist, 1) if dist is not None else None,
        distance_kind=kind,
        drive_minutes=round(drive_min) if drive_min is not None else None,
        straight_km=round(straight, 1) if straight is not None else None,
        warnings=json.loads(row.get("warnings_json") or "[]"),
        url=f"{base_url}/{row['id']}",
    )


def touches_weekend(v: CompetitionView) -> bool:
    """True if any day of the competition is a Saturday or Sunday."""
    d1 = date.fromisoformat(v.date_start)
    d2 = date.fromisoformat(v.date_end) if v.date_end else d1
    if d2 < d1:
        d2 = d1
    if (d2 - d1).days >= 6:
        return True
    return any((d1 + timedelta(days=i)).weekday() >= 5 for i in range((d2 - d1).days + 1))


@dataclass
class Criteria:
    date_from: date | None = None
    date_to: date | None = None
    min_days: int | None = None
    max_days: int | None = None
    max_km: float | None = None
    registration: RegFilter = "any"
    include_hidden: bool = False
    series: str | None = None
    weekends_only: bool = False


@dataclass
class FilterResult:
    items: list[CompetitionView]
    excluded_unknown: dict[str, int]
    total_before_filters: int


def apply_filters(views: list[CompetitionView], c: Criteria) -> FilterResult:
    unknown = {"registration": 0, "duration": 0, "distance": 0}
    out: list[CompetitionView] = []

    for v in views:
        if v.hidden_reason and not c.include_hidden:
            continue
        if c.series is not None and v.parent_name != c.series:
            continue
        d = date.fromisoformat(v.date_start)
        # Filter by the competition's START date.
        if c.date_from and d < c.date_from:
            continue
        if c.date_to and d > c.date_to:
            continue
        if c.weekends_only and not touches_weekend(v):
            continue

        if c.min_days is not None or c.max_days is not None:
            if v.duration_days is None:
                unknown["duration"] += 1
                continue
            if c.min_days is not None and v.duration_days < c.min_days:
                continue
            if c.max_days is not None and v.duration_days > c.max_days:
                continue

        if c.max_km is not None:
            if v.distance_km is None:
                unknown["distance"] += 1
                continue
            if v.distance_km > c.max_km:
                continue

        if c.registration != "any":
            st = v.registration_status
            if st == "unknown":
                unknown["registration"] += 1
                continue
            if c.registration == "open" and st != "open":
                continue
            if c.registration == "not_open" and st == "open":
                continue

        out.append(v)

    out.sort(key=lambda v: (v.distance_km is None, v.distance_km or 0.0, v.date_start, v.start_time or ""))
    return FilterResult(items=out, excluded_unknown=unknown, total_before_filters=len(views))


def summarize_series(items: list[CompetitionView], parents: dict[str, dict]) -> list[dict]:
    """Group filtered competitions by series (parent name).

    `parents` maps parent name -> {"id", "date_start", "date_end", "comment"} for parent
    rows present in the DB (hidden series parents), used for links and the full span.
    """
    groups: dict[str, list[CompetitionView]] = {}
    for v in items:
        if v.parent_name:
            groups.setdefault(v.parent_name, []).append(v)
    out = []
    for name, evs in groups.items():
        evs = sorted(evs, key=lambda v: (v.date_start, v.start_time or ""))
        dists = [v.distance_km for v in evs if v.distance_km is not None]
        venues = sorted({(v.course_name or "").split(" → ")[0] for v in evs if v.course_name})
        p = parents.get(name) or {}
        out.append(
            {
                "name": name,
                "parent_id": p.get("id"),
                "url": p.get("url"),
                "count": len(evs),
                "first_date": evs[0].date_start,
                "last_date": evs[-1].date_end or evs[-1].date_start,
                "next": {"id": evs[0].id, "date_start": evs[0].date_start, "name": evs[0].name,
                         "registration_status": evs[0].registration_status},
                "nearest_km": min(dists) if dists else None,
                "venues": venues,
                "unlocated": sum(1 for v in evs if v.lat is None),
                "event_ids": [v.id for v in evs],
            }
        )
    out.sort(key=lambda g: (g["nearest_km"] is None, g["nearest_km"] or 0.0, g["first_date"]))
    return out
