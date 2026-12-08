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


def _results(text: str) -> list[dict]:
    """Nominatim's answer, a JSON list of results. ValueError for anything else (an error
    page, say), which the client then neither returns nor caches."""
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("not a list of results")
    return data


def _search_raw(s: Settings, params: dict, *, stale_on_error: bool = True) -> list[dict]:
    url = f"{s.nominatim_base_url}/search?{urlencode(params)}"
    resp = _get_client(s).get(url, CACHE_MAX_AGE_S, stale_on_error=stale_on_error, validate=_results)
    return _results(resp.text)


def search_venue(s: Settings, query: str, limit: int = 2) -> list[dict]:
    """Raw Nominatim results (incl. category/type) for venue resolution during sync.

    A failed request raises FetchError even when an expired answer is on disk: the sync
    stops its lookups for the run on the first failure (app.metrix.sync.resolve_locations).
    """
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
    return _search_raw(s, params, stale_on_error=False)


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
