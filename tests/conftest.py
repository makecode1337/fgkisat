"""Shared test setup: no real network, and settings that never read the real .env file."""

from pathlib import Path

import httpx
import pytest

from app.config import Settings

FIXTURES = Path(__file__).parent / "fixtures"

# Stands in for the Metrix Integration code. Leak tests search every output for it.
TEST_CODE = "TESTCODE0123456789abcdef"


@pytest.fixture(autouse=True)
def no_app_environment(monkeypatch):
    """Settings read environment variables (the publish job sets some): tests must not."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail any test that would open a real connection. httpx.MockTransport still works."""

    def refuse(self, request):
        raise AssertionError(f"network access in tests: {request.url.host}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


def make_settings(tmp_path: Path, **kw) -> Settings:
    """Settings for tests: data under tmp_path, a fake Integration code, no .env file."""
    kw.setdefault("metrix_integration_code", TEST_CODE)
    return Settings(_env_file=None, data_dir=tmp_path, **kw)
