"""Polite HTTP client: per-host rate limiting, fixed User-Agent and an on-disk response cache.

Every response body fetched with `get` is stored under data/cache/<host>/<sha256(url)>.body
with a .meta.json sidecar (url, status, fetched_at). Callers pass max_age to decide whether a
cached copy is fresh enough; otherwise a new request is made (respecting the rate limit). A
caller that may ask only so often passes retry_after_s: the time of each attempt is then
kept in an .attempt file next to them, failed attempts included. A caller that passes validate
gets only answers it can use: anything else counts as a failed request and is not cached.

Requests that carry a secret (the Metrix Integration code) use `get_uncached` instead: the
secret travels only in the query parameters, nothing is written to disk and no error message
or log line contains the query string.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)

# httpx logs every request URL, query string included, at INFO level. Some URLs carry the
# Metrix Integration code, so these loggers stay at WARNING wherever this client is used.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class RateLimiter:
    """Ensures at least `interval` seconds between requests (thread-safe)."""

    def __init__(self, interval: float) -> None:
        self.interval = interval
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._last + self.interval - now
            if delay > 0:
                time.sleep(delay)
            self._last = time.monotonic()


@dataclass
class CachedResponse:
    url: str
    status: int
    text: str
    fetched_at: datetime
    from_cache: bool


class FetchError(RuntimeError):
    pass


_COORDS_RE = re.compile(r"-?\d+\.\d+,-?\d+\.\d+(?:;-?\d+\.\d+,-?\d+\.\d+)*")


def _usable(text: str, validate: Callable[[str], object]) -> bool:
    try:
        validate(text)
    except ValueError:
        return False
    return True


def _safe_url_for_log(url: str) -> str:
    """Log only host + path; query strings could contain codes in future endpoints."""
    parts = urlsplit(url)
    # Routing URLs carry coordinates (incl. the home location) in the path.
    path = _COORDS_RE.sub("<coords>", parts.path)
    return f"{parts.netloc}{path}"


class CachingClient:
    def __init__(
        self,
        cache_dir: Path,
        user_agent: str,
        min_interval: float,
        timeout: float = 30.0,
    ) -> None:
        self.cache_dir = cache_dir
        self.min_interval = min_interval
        self._limiters: dict[str, RateLimiter] = {}
        self._limiters_lock = threading.Lock()
        self._http = httpx.Client(
            headers={"User-Agent": user_agent, "Accept-Language": "en"},
            timeout=timeout,
            follow_redirects=True,
        )
        self.requests_made = 0

    def close(self) -> None:
        self._http.close()

    def _limiter(self, host: str) -> RateLimiter:
        with self._limiters_lock:
            if host not in self._limiters:
                self._limiters[host] = RateLimiter(self.min_interval)
            return self._limiters[host]

    def _paths(self, url: str) -> tuple[Path, Path]:
        host = urlsplit(url).netloc or "unknown"
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        d = self.cache_dir / host
        return d / f"{key}.body", d / f"{key}.meta.json"

    def _attempt_path(self, url: str) -> Path:
        return self._paths(url)[0].with_suffix(".attempt")

    def last_attempt(self, url: str) -> datetime | None:
        """When a request for `url` was last sent by a get with retry_after_s, whatever came
        of it. A copy cached before attempts were recorded counts from its fetch time."""
        p = self._attempt_path(url)
        try:
            text = p.read_text(encoding="utf-8").strip()
        except OSError:
            cached = self.read_cache(url)
            return cached.fetched_at if cached else None
        try:
            when = datetime.fromisoformat(text)
            if when.tzinfo is not None:
                return when
        except ValueError:
            pass
        return datetime.fromtimestamp(p.stat().st_mtime, UTC)  # unreadable: when it was written

    def read_cache(self, url: str) -> CachedResponse | None:
        body_p, meta_p = self._paths(url)
        if not (body_p.exists() and meta_p.exists()):
            return None
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            return CachedResponse(
                url=url,
                status=meta["status"],
                text=body_p.read_text(encoding="utf-8"),
                fetched_at=datetime.fromisoformat(meta["fetched_at"]),
                from_cache=True,
            )
        except (OSError, ValueError, KeyError):
            return None

    def _write_cache(self, resp: CachedResponse) -> None:
        body_p, meta_p = self._paths(resp.url)
        body_p.parent.mkdir(parents=True, exist_ok=True)
        body_p.write_text(resp.text, encoding="utf-8")
        meta_p.write_text(
            json.dumps(
                {"url": resp.url, "status": resp.status, "fetched_at": resp.fetched_at.isoformat()}
            ),
            encoding="utf-8",
        )

    def get(
        self,
        url: str,
        max_age_s: float | None = None,
        *,
        stale_on_error: bool = True,
        retry_after_s: float | None = None,
        validate: Callable[[str], object] | None = None,
    ) -> CachedResponse:
        """Return a cached response if younger than max_age_s, else fetch.

        max_age_s=None means "always fetch". When the request fails (a network error or a
        status other than 200), a stale cached copy is returned if one exists, unless
        stale_on_error is False: then FetchError is raised and the copy stays on disk.

        retry_after_s: at most one request in this many seconds, failed ones included. Until
        then the cached copy is returned however old, or FetchError raised without one.

        validate: raises ValueError for a body the caller cannot use. Such an answer counts as
        a failed request and is not cached, and such a copy in the cache counts as none.
        """
        cached = self.read_cache(url)
        if cached is not None and validate is not None and not _usable(cached.text, validate):
            cached = None  # cached before answers were checked
        now = datetime.now(UTC)
        if cached and max_age_s is not None:
            if (now - cached.fetched_at).total_seconds() <= max_age_s:
                return cached
        if retry_after_s is not None:
            last = self.last_attempt(url)
            if last is not None and (now - last).total_seconds() < retry_after_s:
                if cached:
                    return cached
                retry_at = (last + timedelta(seconds=retry_after_s)).isoformat(timespec="seconds")
                raise FetchError(f"not retried before {retry_at}: {_safe_url_for_log(url)}")

        host = urlsplit(url).netloc
        self._limiter(host).wait()
        if retry_after_s is not None:
            # Recorded before sending, so an attempt counts whatever happens to it.
            attempt = self._attempt_path(url)
            attempt.parent.mkdir(parents=True, exist_ok=True)
            attempt.write_text(datetime.now(UTC).isoformat(), encoding="utf-8")
        self.requests_made += 1
        try:
            r = self._http.get(url)
        except httpx.HTTPError as e:
            log.warning("Request failed for %s: %s", _safe_url_for_log(url), type(e).__name__)
            if cached and stale_on_error:
                return cached
            raise FetchError(f"request failed: {_safe_url_for_log(url)}") from e

        log.debug("GET %s -> %s", _safe_url_for_log(url), r.status_code)
        if r.status_code != 200:
            if cached and stale_on_error:
                return cached
            raise FetchError(f"HTTP {r.status_code} for {_safe_url_for_log(url)}")
        if validate is not None and not _usable(r.text, validate):
            log.warning("Unusable response from %s", _safe_url_for_log(url))
            if cached and stale_on_error:
                return cached
            raise FetchError(f"unusable response from {_safe_url_for_log(url)}")

        resp = CachedResponse(
            url=url, status=r.status_code, text=r.text, fetched_at=now, from_cache=False
        )
        self._write_cache(resp)
        return resp

    def get_uncached(self, url: str, params: dict[str, str]) -> str:
        """Fetch `url` with query `params` without the disk cache and return the body.

        For requests whose parameters hold a secret. `url` must be https and must not contain
        a query string. Redirects are not followed: the secret would go along to wherever the
        response points. Errors name only the host and path; the original exception is dropped
        rather than chained, because httpx puts the full URL (with the secret) in its messages.
        """
        parts = urlsplit(url)
        if parts.query:
            raise ValueError("pass query values in params, not in the url")
        if parts.scheme != "https":
            raise ValueError(f"a request that carries a secret must use https: {_safe_url_for_log(url)}")
        self._limiter(parts.netloc).wait()
        self.requests_made += 1
        failure = None
        try:
            r = self._http.get(url, params=params, follow_redirects=False)
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            failure = type(e).__name__
        if failure is not None:
            # Raised outside the except block so the httpx exception is not even the context.
            log.warning("Request failed for %s: %s", _safe_url_for_log(url), failure)
            raise FetchError(f"request failed: {_safe_url_for_log(url)} ({failure})")
        log.debug("GET %s -> %s (uncached)", _safe_url_for_log(url), r.status_code)
        if r.is_redirect:
            target = _safe_url_for_log(r.headers.get("location", ""))
            raise FetchError(f"HTTP {r.status_code} redirect from {_safe_url_for_log(url)} to {target} not followed")
        if r.status_code != 200:
            raise FetchError(f"HTTP {r.status_code} for {_safe_url_for_log(url)}")
        return r.text
