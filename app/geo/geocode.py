"""Address search via Nominatim (OpenStreetMap).

Usage policy: max 1 request/s, identifying User-Agent, cache results.
https://operations.osmfoundation.org/policies/nominatim/
"""

from __future__ import annotations

import json
from urllib.parse import urlencode

from app.config import Settings
from app.metrix.client import CachingClient

CACHE_MAX_AGE_S = 30 * 24 * 3600
MAX_QUERY_LEN = 200

_client: CachingClient | None = None


def _get_client(s: Settings) -> CachingClient:
    global _client
    if _client is None:
        _client = CachingClient(s.cache_dir, s.http_user_agent, s.min_request_interval_s)
    return _client


def _search_raw(s: Settings, params: dict) -> list[dict]:
    url = f"{s.nominatim_base_url}/search?{urlencode(params)}"
    resp = _get_client(s).get(url, CACHE_MAX_AGE_S)
    data = json.loads(resp.text)
    return data if isinstance(data, list) else []


def search_venue(s: Settings, query: str, limit: int = 2) -> list[dict]:
    """Raw Nominatim results (incl. category/type) for venue resolution during sync."""
    q = " ".join(query.split())[:MAX_QUERY_LEN]
    if len(q) < 2:
        return []
    params = {
        "q": q,
        "format": "jsonv2",
        "limit": limit,
        "countrycodes": s.country_code.lower(),
        "accept-language": "fi",
    }
    return _search_raw(s, params)


def search(s: Settings, query: str, limit: int = 5) -> list[dict]:
    q = " ".join(query.split())[:MAX_QUERY_LEN]
    if len(q) < 2:
        return []
    params = {
        "q": q,
        "format": "jsonv2",
        "limit": limit,
        "countrycodes": s.country_code.lower(),
        "accept-language": "fi",
    }
    results = _search_raw(s, params)
    return [
        {"label": r.get("display_name", ""), "lat": float(r["lat"]), "lng": float(r["lon"])}
        for r in results
        if "lat" in r and "lon" in r
    ]
