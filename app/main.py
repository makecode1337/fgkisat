"""FastAPI entry point: API, static frontend and a lightweight periodic sync thread."""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.config import PROJECT_ROOT, get_settings
from app.db import init_db, session
from app.metrix.sync import run_sync, seconds_until_request_allowed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx request logging is silenced in app.metrix.client.
log = logging.getLogger("app")

CHECK_EVERY_S = 300  # how often the scheduler wakes up to check whether a sync is due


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
    if s.auto_sync:
        threading.Thread(target=_scheduler, args=(stop,), daemon=True, name="sync-scheduler").start()
    else:
        log.info("Automatic sync is off (AUTO_SYNC=false); the refresh button still fetches")
    yield
    stop.set()


app = FastAPI(title="discgolfMetrixDashboard", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.mount("/", StaticFiles(directory=PROJECT_ROOT / "static", html=True), name="static")
