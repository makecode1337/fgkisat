"""Export job for the static site: sync from Metrix, then build the site folder.

Run with `python -m app.export`. The site folder gets the frontend files from static/
and data/competitions.json. The data file holds raw competition rows only. Everything
that depends on the viewer or the clock (registration status, distances, sorting) is
computed in the browser and must not be baked in here.

If the sync fails, the existing data file is left untouched and the process exits non-zero,
so the published site keeps showing the previous data. If the previous request to Metrix was
too recent, nothing is fetched and the site is built from the stored data: running the job
more often (or by hand) never means more requests.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from app.config import PROJECT_ROOT, Settings, get_settings
from app.db import init_db, last_successful_sync, session
from app.metrix.sync import METRIX_TZ, add_months, run_sync

log = logging.getLogger("app.export")

DEFAULT_SITE_DIR = PROJECT_ROOT / "site"
STATIC_DIR = PROJECT_ROOT / "static"
DATA_FILE = Path("data") / "competitions.json"  # relative to the site folder
# Tells the frontend to use the in-browser data layer (static/store.js) instead of the HTTP API.
STATIC_CONFIG_JS = '// Written by app.export.\nwindow.APP_CONFIG = { mode: "static" };\n'
# 3: a registration bound may be an interval "earliest/latest" (app.metrix.api). A page of
# version 2 would read one as "open", so it refuses this file instead (static/store.js).
SCHEMA_VERSION = 3

# Columns copied as-is from the competitions table. Nothing else reaches the public file.
# Metrix's comment field is left out on purpose: organisers write their names and phone
# numbers there, and the public site sends players to Metrix for such details. The local
# server version still shows it.
PLAIN_FIELDS = (
    "id", "name", "parent_name", "date_start", "date_end", "start_time", "course_name",
    "lat", "lng", "location_source", "location_note", "reg_start", "reg_end",
    "registered_players", "pdga_tier", "hidden_reason",
)


class ExportError(RuntimeError):
    pass


def _competition(row) -> dict:
    out = {k: row[k] for k in PLAIN_FIELDS}
    out["warnings"] = json.loads(row["warnings_json"] or "[]")
    return out


def build_export(conn, settings: Settings) -> dict:
    """Build the export document from the current database contents.

    `generated_at` is when the data was last fetched successfully, not when this
    function ran, so the site never claims fresher data than it has.
    """
    ok = last_successful_sync(conn)
    if ok is None:
        raise ExportError("no successful sync in the database")
    window_from = datetime.fromisoformat(ok["started_at"]).astimezone(METRIX_TZ).date()
    rows = conn.execute("SELECT * FROM competitions ORDER BY id").fetchall()
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": ok["finished_at"],
        "window": {
            "from": window_from.isoformat(),
            "to": add_months(window_from, settings.window_months).isoformat(),
        },
        "metrix_base_url": settings.metrix_base_url,
        "competitions": [_competition(r) for r in rows],
    }


def write_json_atomic(data: dict, path: Path) -> None:
    """Write via a temp file and rename, so readers never see a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def assemble_site(site_dir: Path, static_dir: Path = STATIC_DIR) -> None:
    """Copy the frontend into the site folder and switch it to static mode."""
    shutil.copytree(static_dir, site_dir, dirs_exist_ok=True)
    (site_dir / "config.js").write_text(STATIC_CONFIG_JS, encoding="utf-8")


def export(settings: Settings, out: Path, sync: bool = True) -> dict:
    """Sync (unless disabled) and write the data file. Raises ExportError without touching `out`."""
    init_db(settings.db_path)
    if sync:
        result = run_sync(settings)
        if result.get("status") == "too_soon":
            log.info("Building the site from the stored data; the next fetch is allowed in %d min",
                     -(-result["retry_after_s"] // 60))
        elif result.get("status") != "ok":
            raise ExportError(f"sync failed: {result.get('error') or result.get('status')}")
    with session(settings.db_path) as conn:
        data = build_export(conn, settings)
    write_json_atomic(data, out)
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the static site folder: frontend files and competition data.")
    parser.add_argument(
        "--site-dir", type=Path, default=DEFAULT_SITE_DIR, help=f"site folder (default: {DEFAULT_SITE_DIR})"
    )
    parser.add_argument(
        "--no-sync", action="store_true",
        help="skip fetching from Metrix and export what the local database already has",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx request logging is silenced in app.metrix.client.

    out = args.site_dir / DATA_FILE
    try:
        data = export(get_settings(), out, sync=not args.no_sync)
    except ExportError as e:
        log.error("Export aborted, existing data file left untouched: %s", e)
        return 1
    assemble_site(args.site_dir)
    log.info(
        "Exported %d competitions (data from %s) to %s, %d bytes",
        len(data["competitions"]), data["generated_at"], out, out.stat().st_size,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
