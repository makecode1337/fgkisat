"""Persist user preferences (home location) in data/settings.json (gitignored)."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

from app.geo.distance import Point

_lock = threading.Lock()


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    # Earlier versions stored a player profile (rating, birth year, gender) here. It is no
    # longer used, so it is dropped the next time the file is written.
    data.pop("profile", None)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def get_home(path: Path) -> dict | None:
    home = _read(path).get("home")
    if not isinstance(home, dict):
        return None
    try:
        Point(float(home["lat"]), float(home["lng"]))
    except (KeyError, TypeError, ValueError):
        return None
    return home


def get_home_point(path: Path) -> Point | None:
    h = get_home(path)
    return Point(float(h["lat"]), float(h["lng"])) if h else None


def set_home(path: Path, lat: float, lng: float, label: str | None) -> dict:
    Point(lat, lng)  # validates
    with _lock:
        data = _read(path)
        data["home"] = {"lat": lat, "lng": lng, "label": (label or "").strip()[:200]}
        _write(path, data)
        return data["home"]


def clear_home(path: Path) -> None:
    with _lock:
        data = _read(path)
        data.pop("home", None)
        _write(path, data)

