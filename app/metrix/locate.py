"""Resolve competition venues to coordinates.

The competitions API gives a course id and a free-text venue name but no coordinates.
They are resolved conservatively, in this order:

1. course_id: the competition's course id is in Metrix's own course registry
   (api.php?content=courses_list) with coordinates. This is Metrix's exact location.
2. course_registry: the venue text equals a course "Fullname" in the registry that has
   coordinates.
3. nominatim: otherwise an OpenStreetMap Nominatim search for the venue text (plus the
   registry's city, if known) returns exactly ONE result of a venue-like category.
   Ambiguous or empty results are rejected.

Nothing else is attempted: competition names are never mined for place names.
"""

from __future__ import annotations

import html
import json
import math
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from app.filters import FINLAND_BBOX
from app.geo.distance import valid_coordinates

# Nominatim result categories that plausibly describe a disc golf venue.
VENUE_CATEGORIES = {"leisure", "amenity", "building", "sport", "tourism", "club"}
IGNORED_VENUES = {"", "tba", "tbd", "-", "?", "ilmoitetaan myöhemmin"}
MIN_PART_LEN = 6

GeocodeFn = Callable[[str], list[dict]]


@dataclass
class Location:
    lat: float
    lng: float
    source: str  # course_id | course_registry | nominatim
    note: str  # matched registry name or Nominatim display name


def norm(s: str | None) -> str:
    s = html.unescape(s or "").replace("&rarr;", "→")
    return re.sub(r"\s+", " ", s).strip().lower()


@dataclass
class RegistryEntry:
    fullname: str
    city: str | None
    lat: float | None
    lng: float | None


class CourseRegistry:
    def __init__(self, courses: list[dict]) -> None:
        self._by_name: dict[str, list[RegistryEntry]] = defaultdict(list)
        self._by_id: dict[int, RegistryEntry] = {}
        for c in courses:
            if not isinstance(c, dict):
                continue
            try:
                lat, lng = float(c.get("X") or 0), float(c.get("Y") or 0)
            except (TypeError, ValueError):
                lat = lng = 0.0
            # 0 means "not set". A value off the globe (e.g. 6123456) is a typing error, not a
            # place; possible coordinates abroad are kept, and the site warns about them.
            valid = valid_coordinates(lat, lng) and lat != 0.0 and lng != 0.0
            entry = RegistryEntry(
                fullname=html.unescape(c.get("Fullname") or c.get("Name") or ""),
                city=(c.get("City") or "").strip() or None,
                lat=lat if valid else None,
                lng=lng if valid else None,
            )
            cid = str(c.get("ID") or "").strip()
            if cid.isascii() and cid.isdigit():
                self._by_id[int(cid)] = entry
            name = norm(c.get("Fullname") or c.get("Name"))
            if name:
                self._by_name[name].append(entry)

    @classmethod
    def from_json(cls, text: str) -> CourseRegistry:
        """The registry from Metrix's courses_list answer ({"courses": [...]} or a bare list).

        Raises ValueError for anything else, an empty list included: Finland has hundreds of
        courses, so that is an error page or a changed format, not a registry.
        """
        data = json.loads(text)
        courses = data.get("courses") if isinstance(data, dict) else data
        if not isinstance(courses, list) or not courses:
            raise ValueError("not a course registry")
        return cls(courses)

    def __len__(self) -> int:
        return len(self._by_name)

    def lookup(self, venue: str) -> list[RegistryEntry]:
        return self._by_name.get(norm(venue), [])

    def by_id(self, course_id: int | None) -> RegistryEntry | None:
        return self._by_id.get(course_id) if course_id is not None else None


def _nominatim_coords(r: dict) -> tuple[float, float] | None:
    """A Nominatim result's coordinates, or None when they are missing, not numbers or not
    in Finland (a name can match a place abroad)."""
    try:
        lat, lng = float(r["lat"]), float(r["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    lat_min, lat_max, lng_min, lng_max = FINLAND_BBOX
    if not (math.isfinite(lat) and math.isfinite(lng) and lat_min <= lat <= lat_max and lng_min <= lng <= lng_max):
        return None
    return lat, lng


def _unique_venue(results: list[dict]) -> dict | None:
    if len(results) != 1:
        return None
    r = results[0]
    if r.get("category") not in VENUE_CATEGORIES:
        return None
    return r


def nominatim_queries(venue: str, city: str | None) -> list[str]:
    """Full text first, then comma-separated parts (longest first), each optionally with city."""
    text = " ".join(html.unescape(venue).replace("→", ",").split())
    parts = [p.strip() for p in text.split(",")]
    parts = [p for p in parts if len(p) >= MIN_PART_LEN and re.search(r"[A-Za-zÅÄÖåäö]{3}", p)]
    candidates = [text] + sorted((p for p in parts if p != text), key=len, reverse=True)
    out: list[str] = []
    for c in candidates:
        q = f"{c}, {city}" if city and city.lower() not in c.lower() else c
        if q not in out:
            out.append(q)
    return out


def resolve(
    venue: str,
    registry: CourseRegistry | None,
    geocode: GeocodeFn | None,
    course_id: int | None = None,
) -> Location | None:
    city = None
    if registry is not None:
        known = registry.by_id(course_id)
        if known is not None:
            if known.lat is not None:
                return Location(known.lat, known.lng, "course_id", known.fullname)
            city = known.city
            venue = venue or known.fullname

    if norm(venue) in IGNORED_VENUES:
        return None

    if registry is not None:
        entries = registry.lookup(venue)
        coords = {(round(e.lat, 4), round(e.lng, 4)) for e in entries if e.lat is not None}
        if len(coords) == 1:
            e = next(e for e in entries if e.lat is not None)
            return Location(e.lat, e.lng, "course_registry", e.fullname)
        cities = {e.city for e in entries if e.city}
        if city is None and len(cities) == 1:
            city = cities.pop()

    if geocode is None:
        return None
    for q in nominatim_queries(venue, city):
        r = _unique_venue(geocode(q))
        coords = _nominatim_coords(r) if r else None
        if coords:
            return Location(*coords, "nominatim", r.get("display_name", q))
    return None
