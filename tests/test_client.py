import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.metrix.client import CachingClient, FetchError
from tests.conftest import TEST_CODE

URL = "https://discgolfmetrix.com/api.php"
PARAMS = {"content": "competitions", "code": TEST_CODE}


def client_with(tmp_path, handler):
    c = CachingClient(tmp_path / "cache", "test-agent", min_interval=0.0)
    real = c._http
    c._http = httpx.Client(transport=httpx.MockTransport(handler), headers=real.headers, follow_redirects=True)
    real.close()
    return c


def files_under(path):
    return [p for p in path.rglob("*") if p.is_file()] if path.exists() else []


def test_get_uncached_returns_the_body_and_writes_nothing(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, text='{"Competitions":[]}')

    c = client_with(tmp_path, handler)
    assert c.get_uncached(URL, PARAMS) == '{"Competitions":[]}'
    assert c.requests_made == 1
    assert dict(seen[0].url.params) == PARAMS
    assert seen[0].headers["User-Agent"] == "test-agent"
    assert files_under(tmp_path) == []


def test_get_uncached_waits_for_the_rate_limiter(tmp_path, monkeypatch):
    waits = []

    class Limiter:
        def wait(self):
            waits.append(1)

    c = client_with(tmp_path, lambda r: httpx.Response(200, text="ok"))
    monkeypatch.setattr(c, "_limiter", lambda host: Limiter())
    c.get_uncached(URL, PARAMS)
    c.get_uncached(URL, PARAMS)
    assert len(waits) == 2


def test_network_error_does_not_leak_the_query(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)

    def handler(request):
        raise httpx.ConnectError(f"cannot connect to {request.url}", request=request)

    c = client_with(tmp_path, handler)
    with pytest.raises(FetchError) as e:
        c.get_uncached(URL, PARAMS)
    msg = str(e.value)
    assert msg == "request failed: discgolfmetrix.com/api.php (ConnectError)"
    assert e.value.__cause__ is None and e.value.__context__ is None
    assert TEST_CODE not in caplog.text and "code=" not in caplog.text
    assert files_under(tmp_path) == []


def test_http_error_status_does_not_leak_the_query(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    c = client_with(tmp_path, lambda r: httpx.Response(503, text=f"busy {r.url}"))
    with pytest.raises(FetchError) as e:
        c.get_uncached(URL, PARAMS)
    assert str(e.value) == "HTTP 503 for discgolfmetrix.com/api.php"
    assert TEST_CODE not in caplog.text
    assert files_under(tmp_path) == []


def test_httpx_request_log_lines_are_silenced(tmp_path, caplog):
    """httpx logs the full URL at INFO; with the code in the query that would leak it."""
    caplog.set_level(logging.DEBUG)
    c = client_with(tmp_path, lambda r: httpx.Response(200, text="ok"))
    c.get_uncached(URL, PARAMS)
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert TEST_CODE not in caplog.text


def test_query_in_url_is_refused(tmp_path):
    c = client_with(tmp_path, lambda r: httpx.Response(200, text="ok"))
    with pytest.raises(ValueError):
        c.get_uncached(URL + "?code=x", {})
    assert c.requests_made == 0


def test_cached_get_still_uses_the_disk_cache(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, text="registry")

    c = client_with(tmp_path, handler)
    url = "https://discgolfmetrix.com/api.php?content=courses_list&country_code=FI"
    assert c.get(url, 3600).text == "registry"
    assert c.get(url, 3600).from_cache
    assert len(calls) == 1
    assert len(files_under(tmp_path / "cache")) == 2  # body + meta


@pytest.mark.parametrize("failure", ["status", "network"])
def test_a_failed_request_falls_back_to_the_old_copy_unless_told_not_to(tmp_path, failure):
    up = True

    def handler(request):
        if up:
            return httpx.Response(200, text="old answer")
        if failure == "status":
            return httpx.Response(503, text="unavailable")
        raise httpx.ConnectTimeout("timed out", request=request)

    c = client_with(tmp_path, handler)
    url = "https://nominatim.openstreetmap.org/search?q=Sompio"
    c.get(url)
    up = False
    old = c.get(url)  # max_age_s=None: always asks first
    assert old.text == "old answer" and old.from_cache
    with pytest.raises(FetchError):
        c.get(url, stale_on_error=False)
    assert c.read_cache(url).text == "old answer"  # the copy stays on disk


DAY = 24 * 3600
REGISTRY = "https://discgolfmetrix.com/api.php?content=courses_list&country_code=FI"


def age_files(cache, suffix: str, hours: float) -> None:
    """Move the times in the cache's `suffix` files (attempt markers or metadata) back."""
    files = list(cache.rglob(f"*{suffix}"))
    assert files
    for f in files:
        if suffix == ".attempt":
            f.write_text((datetime.fromisoformat(f.read_text()) - timedelta(hours=hours)).isoformat())
        else:
            meta = json.loads(f.read_text())
            meta["fetched_at"] = (datetime.fromisoformat(meta["fetched_at"]) - timedelta(hours=hours)).isoformat()
            f.write_text(json.dumps(meta))


def test_with_retry_after_a_failed_request_counts_as_the_attempt(tmp_path):
    calls = []
    status = 503

    def handler(request):
        calls.append(request)
        return httpx.Response(status, text="registry")

    c = client_with(tmp_path, handler)
    with pytest.raises(FetchError):
        c.get(REGISTRY, DAY, retry_after_s=DAY)
    status = 200
    with pytest.raises(FetchError, match="not retried"):
        c.get(REGISTRY, DAY, retry_after_s=DAY)  # within a day of the failed attempt
    assert len(calls) == 1
    age_files(tmp_path / "cache", ".attempt", hours=24)
    assert c.get(REGISTRY, DAY, retry_after_s=DAY).text == "registry"
    assert len(calls) == 2


def test_with_retry_after_an_old_copy_is_used_without_asking_again(tmp_path):
    up = True
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, text="registry v1") if up else httpx.Response(503)

    c = client_with(tmp_path, handler)
    c.get(REGISTRY, DAY, retry_after_s=DAY)
    age_files(tmp_path / "cache", ".meta.json", hours=48)  # two days on: the copy is old
    age_files(tmp_path / "cache", ".attempt", hours=48)
    up = False
    assert c.get(REGISTRY, DAY, retry_after_s=DAY).text == "registry v1"  # asked, failed, old copy
    assert c.get(REGISTRY, DAY, retry_after_s=DAY).text == "registry v1"  # not asked again today
    assert len(calls) == 2


def test_an_old_copy_without_an_attempt_record_counts_from_its_fetch_time(tmp_path):
    """Copies cached before attempts were recorded: the fetch was the last attempt."""
    calls = []
    c = client_with(tmp_path, lambda r: calls.append(r) or httpx.Response(200, text="registry"))
    c.get(REGISTRY)  # without retry_after_s nothing records the attempt
    assert not list((tmp_path / "cache").rglob("*.attempt"))
    age_files(tmp_path / "cache", ".meta.json", hours=23)
    assert c.get(REGISTRY, 3600, retry_after_s=DAY).from_cache  # fetched 23 h ago: not yet
    age_files(tmp_path / "cache", ".meta.json", hours=2)
    assert not c.get(REGISTRY, 3600, retry_after_s=DAY).from_cache  # 25 h ago: asked again
    assert len(calls) == 2


def test_an_unusable_answer_is_not_cached(tmp_path):
    body = "<html>busy</html>"
    c = client_with(tmp_path, lambda r: httpx.Response(200, text=body))
    with pytest.raises(FetchError, match="unusable"):
        c.get(REGISTRY, DAY, validate=json.loads)
    assert files_under(tmp_path / "cache") == []
    body = '{"courses": [1]}'
    assert c.get(REGISTRY, DAY, validate=json.loads).text == body
    body = "<html>busy</html>"  # later the old copy is used instead, and kept
    assert c.get(REGISTRY, validate=json.loads).text == '{"courses": [1]}'
    with pytest.raises(FetchError, match="unusable"):
        c.get(REGISTRY, validate=json.loads, stale_on_error=False)
    assert c.read_cache(REGISTRY).text == '{"courses": [1]}'


def test_an_unusable_copy_in_the_cache_counts_as_none(tmp_path):
    """A copy cached before answers were checked is asked for again, however fresh."""
    answers = iter(["<html>busy</html>", '{"courses": [1]}'])
    c = client_with(tmp_path, lambda r: httpx.Response(200, text=next(answers)))
    c.get(REGISTRY)
    assert c.get(REGISTRY, DAY, validate=json.loads).text == '{"courses": [1]}'
    assert c.read_cache(REGISTRY).text == '{"courses": [1]}'


def test_tests_cannot_reach_the_real_network():
    with pytest.raises(AssertionError, match="network access in tests"):
        httpx.get("https://discgolfmetrix.com/")


def test_a_secret_request_does_not_follow_a_redirect(tmp_path):
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://elsewhere.example/api.php"})

    c = client_with(tmp_path, handler)
    with pytest.raises(FetchError) as e:
        c.get_uncached(URL, PARAMS)
    assert seen == ["discgolfmetrix.com"]
    assert "elsewhere.example/api.php" in str(e.value) and TEST_CODE not in str(e.value)


def test_a_secret_request_needs_https(tmp_path):
    c = client_with(tmp_path, lambda r: httpx.Response(200, text="ok"))
    with pytest.raises(ValueError):
        c.get_uncached("http://discgolfmetrix.com/api.php", PARAMS)
    assert c.requests_made == 0
