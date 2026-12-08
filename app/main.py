"""FastAPI entry point: API, static frontend and a lightweight periodic sync thread."""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.routes import router
from app.config import PROJECT_ROOT, get_settings
from app.db import init_db, session
from app.metrix.sync import run_sync, seconds_until_request_allowed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx request logging is silenced in app.metrix.client.
log = logging.getLogger("app")

CHECK_EVERY_S = 300  # how often the scheduler wakes up to check whether a sync is due
# The server listens on this machine only (see README and contrib/).
LOCAL_HOSTS = ["127.0.0.1", "localhost"]
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _sync_due() -> bool:
    """True when no request went to Metrix within sync_interval_hours.

    Failed runs count as well: an error is retried after the same interval, not at every
    check. run_sync enforces the same limit; this only keeps the log quiet.
    """
    s = get_settings()
    with session(s.db_path) as conn:
        return seconds_until_request_allowed(conn, datetime.now(UTC), s.sync_interval_hours * 3600) == 0


def _tick() -> None:
    """One scheduler check."""
    try:
        if _sync_due():
            log.info("Starting scheduled sync")
            run_sync(get_settings())
    except Exception:
        log.exception("Scheduled sync crashed")


def _scheduler(stop: threading.Event) -> None:
    while not stop.is_set():
        _tick()
        stop.wait(CHECK_EVERY_S)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    init_db(s.db_path)
    stop = threading.Event()
    if not s.auto_sync:
        log.info("Automatic sync is off (AUTO_SYNC=false); the refresh button still fetches")
    elif s.metrix_integration_code is None:
        # Every run would fail before sending anything, and such a run does not delay the
        # next: the scheduler would log an error and add a run at every check.
        log.warning("METRIX_INTEGRATION_CODE is not set, so automatic sync is off; set it in .env and restart")
    else:
        threading.Thread(target=_scheduler, args=(stop,), daemon=True, name="sync-scheduler").start()
    yield
    stop.set()


app = FastAPI(title="fgkisat", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """Refuse requests that change something when another web page sends them (CSRF).

    Browsers send Origin with such requests; tools like curl send none and are allowed.
    PUT and DELETE with JSON already need a CORS preflight, which this server never grants,
    but a plain POST to /api/refresh does not.
    """
    origin = request.headers.get("origin")
    if request.method not in SAFE_METHODS and origin is not None and urlsplit(origin).hostname not in LOCAL_HOSTS:
        return JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
    return await call_next(request)


# A foreign page whose domain is made to resolve to 127.0.0.1 (DNS rebinding) would send its
# own name in the Host header: refusing it keeps /api/home (the home location) private.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)
app.include_router(router)
app.mount("/", StaticFiles(directory=PROJECT_ROOT / "static", html=True), name="static")
