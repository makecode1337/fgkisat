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
from app.db import init_db, last_successful_sync, session
from app.metrix.sync import run_sync

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx request logging is silenced in app.metrix.client.
log = logging.getLogger("app")

CHECK_EVERY_S = 300  # how often the scheduler wakes up to check staleness


def _is_stale() -> bool:
    s = get_settings()
    with session(s.db_path) as conn:
        ok = last_successful_sync(conn)
    if not ok:
        return True
    age_h = (datetime.now(UTC) - datetime.fromisoformat(ok["finished_at"])).total_seconds() / 3600
    return age_h >= s.sync_interval_hours


def _scheduler(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            if _is_stale():
                log.info("Data is stale, starting scheduled sync")
                run_sync(get_settings())
        except Exception:
            log.exception("Scheduled sync crashed")
        stop.wait(CHECK_EVERY_S)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    init_db(s.db_path)
    stop = threading.Event()
    t = threading.Thread(target=_scheduler, args=(stop,), daemon=True, name="sync-scheduler")
    t.start()
    yield
    stop.set()


app = FastAPI(title="discgolfMetrixDashboard", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.mount("/", StaticFiles(directory=PROJECT_ROOT / "static", html=True), name="static")
