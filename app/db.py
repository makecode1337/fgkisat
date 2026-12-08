"""SQLite schema and helpers. One short-lived connection per unit of work."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

# Version 1 held data read from Metrix's public pages; version 2 holds the competitions API.
SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS competitions (
    id                 INTEGER PRIMARY KEY,
    parent_id          INTEGER,         -- Metrix parent competition (a series or a multi-round event)
    name               TEXT NOT NULL,
    parent_name        TEXT,            -- the part of the name before the first " → "
    date_start         TEXT NOT NULL,   -- ISO date
    date_end           TEXT,            -- ISO date
    start_time         TEXT,            -- HH:MM
    course_id          INTEGER,
    course_name        TEXT,
    lat                REAL,
    lng                REAL,
    location_source    TEXT,            -- course_id | course_registry | nominatim | NULL
    location_note      TEXT,
    comment            TEXT,
    reg_start          TEXT,            -- ISO datetime with offset, or "earliest/latest" (app.metrix.api)
    reg_end            TEXT,
    registered_players INTEGER,
    pdga_tier          TEXT,
    hidden_reason      TEXT,            -- series_parent | round_of_parent | NULL
    seen_run           INTEGER,         -- sync_runs.id of the run that last listed it
    warnings_json      TEXT
);
CREATE INDEX IF NOT EXISTS idx_comp_date ON competitions(date_start);

CREATE TABLE IF NOT EXISTS drive_cache (
    home_key   TEXT NOT NULL,              -- "lat,lng" rounded to 4 decimals
    dest_key   TEXT NOT NULL,
    km         REAL,                       -- NULL = no drivable route
    minutes    REAL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (home_key, dest_key)
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    status        TEXT NOT NULL,           -- running | ok | error
    requests_made INTEGER DEFAULT 0,
    competitions  INTEGER,
    without_coordinates INTEGER,           -- visible competitions without a known location
    error         TEXT
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Path) -> None:
    """Create the schema. A database of an older layout loses its competition data.

    Competition rows are fetched again on every sync, so an old layout is simply dropped.
    Its sync history goes too: the old runs describe data that is no longer there, and
    an export must not present an empty table as the result of an old successful run.
    The driving distance cache is kept.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            conn.execute("DROP TABLE IF EXISTS competition_divisions")
            conn.execute("DROP TABLE IF EXISTS competitions")
            conn.execute("DROP TABLE IF EXISTS sync_runs")
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    finally:
        conn.close()


@contextmanager
def session(db_path: Path):
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def last_successful_sync(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sync_runs WHERE status='ok' ORDER BY id DESC LIMIT 1"
    ).fetchone()


def latest_sync(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()


def last_request_run(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """The latest sync run that may have sent a request to Metrix, whatever its outcome.

    Only a failed run known to have ended before any request (requests_made = 0, e.g.
    without the Integration code) is skipped. A run still marked running counts even though
    its requests_made is not written yet (the column defaults to 0), and so does one whose
    process died.
    """
    return conn.execute(
        "SELECT * FROM sync_runs WHERE status != 'error' OR requests_made IS NULL OR requests_made > 0 "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
