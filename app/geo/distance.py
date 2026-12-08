"""Distance calculation behind a small provider interface.

v1 uses great-circle (haversine) distance. A driving-distance provider (e.g. OSRM)
can implement the same protocol later without touching callers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

EARTH_RADIUS_KM = 6371.0088  # mean Earth radius (IUGG)


def valid_coordinates(lat: float, lng: float) -> bool:
    """True for a point on the globe: latitude within ±90 and longitude within ±180 (NaN is not)."""
    return -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0


@dataclass(frozen=True)
class Point:
    lat: float
    lng: float

    def __post_init__(self) -> None:
        if not valid_coordinates(self.lat, self.lng):
            raise ValueError(f"invalid coordinates: {self.lat}, {self.lng}")


def haversine_km(a: Point, b: Point) -> float:
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    dlat = lat2 - lat1
    dlng = math.radians(b.lng - a.lng)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


class DistanceProvider(Protocol):
    kind: str  # e.g. "straight_line", "driving"

    def distance_km(self, origin: Point, dest: Point) -> float | None: ...


class HaversineProvider:
    kind = "straight_line"

    def distance_km(self, origin: Point, dest: Point) -> float | None:
        return haversine_km(origin, dest)
