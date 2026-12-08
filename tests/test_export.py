import json
from datetime import UTC, datetime, timedelta

import pytest

from app import export as export_mod
from app.config import Settings
from app.db import connect, init_db
from app.export import ExportError, build_export, export, main
from tests.conftest import make_settings


def _settings(tmp_path) -> Settings:
    return make_settings(tmp_path, window_months=6)


def _seed(settings: Settings, with_sync: bool = True) -> None:
    init_db(settings.db_path)
    conn = connect(settings.db_path)
    conn.execute(
        """
        INSERT INTO competitions (id, parent_id, name, parent_name, date_start, date_end, start_time, course_id,
            course_name, lat, lng, location_source, comment, reg_start, reg_end, registered_players, pdga_tier,
            seen_run, warnings_json)
        VALUES (20, NULL, 'Open', NULL, '2026-12-05', '2026-12-06', '09:00', 64, 'Course A',
            60.2, 24.9, 'course_id', 'note', '2026-11-20T18:00:00+02:00',
            '2026-12-01T00:00:00+02:00/2026-12-01T23:59:59+02:00', 40, 'C', 1, '["invalid registration end time"]')
        """
    )
    conn.execute(
        "INSERT INTO competitions (id, name, date_start, hidden_reason) VALUES (10, 'Series', '2026-12-01', 'series_parent')"
    )
    if with_sync:
        conn.execute(
            "INSERT INTO sync_runs (started_at, finished_at, status) VALUES (?,?,'ok')",
            ("2026-11-14T23:30:00+00:00", "2026-11-14T23:31:00+00:00"),
        )
        # A later failed run must not change what the export reports.
        conn.execute(
            "INSERT INTO sync_runs (started_at, finished_at, status) VALUES (?,?,'error')",
            ("2026-11-15T08:00:00+00:00", "2026-11-15T08:00:05+00:00"),
        )
    conn.commit()
    conn.close()


def test_build_export_structure(tmp_path):
    s = _settings(tmp_path)
    _seed(s)
    conn = connect(s.db_path)
    data = build_export(conn, s)

    assert data["generated_at"] == "2026-11-14T23:31:00+00:00"
    # 23:30 UTC is already the next day in Helsinki, which is the day the sync queried from.
    assert data["window"] == {"from": "2026-11-15", "to": "2027-05-15"}
    assert data["metrix_base_url"] == s.metrix_base_url
    assert data["schema_version"] == 3
    assert "type_names" not in data

    comps = data["competitions"]
    assert [c["id"] for c in comps] == [10, 20]  # hidden rows are kept, ordered by id
    assert comps[0]["hidden_reason"] == "series_parent"

    c = comps[1]
    assert c["warnings"] == ["invalid registration end time"]
    assert (c["lat"], c["lng"], c["registered_players"], c["pdga_tier"]) == (60.2, 24.9, 40, "C")
    assert c["location_source"] == "course_id"
    # Internal columns stay out of the public file.
    for key in ("parent_id", "course_id", "seen_run", "warnings_json"):
        assert key not in c
    # The organiser's comment can hold names and phone numbers: it stays off the public site.
    assert "comment" not in c
    assert c["reg_start"] == "2026-11-20T18:00:00+02:00"
    # A bound known only to the day is passed on as it is; the browser reads it (static/core.js).
    assert c["reg_end"] == "2026-12-01T00:00:00+02:00/2026-12-01T23:59:59+02:00"


def test_export_rows_have_exactly_the_published_fields(tmp_path):
    """A new database column must not reach the public file unnoticed."""
    s = _settings(tmp_path)
    _seed(s)
    for c in build_export(connect(s.db_path), s)["competitions"]:
        assert list(c) == [*export_mod.PLAIN_FIELDS, "warnings"]


def test_unknown_values_stay_unknown(tmp_path):
    s = _settings(tmp_path)
    _seed(s)
    c = build_export(connect(s.db_path), s)["competitions"][0]
    assert c["lat"] is None and c["registered_players"] is None and c["date_end"] is None
    assert c["reg_start"] is None and c["warnings"] == []


def test_no_viewer_or_clock_dependent_fields(tmp_path):
    s = _settings(tmp_path)
    _seed(s)
    c = build_export(connect(s.db_path), s)["competitions"][1]
    for key in ("registration_status", "distance_km", "drive_minutes", "straight_km", "duration_days"):
        assert key not in c


def test_export_writes_valid_json(tmp_path):
    s = _settings(tmp_path)
    _seed(s)
    out = tmp_path / "site" / "data" / "competitions.json"
    export(s, out, sync=False)
    assert len(json.loads(out.read_text(encoding="utf-8"))["competitions"]) == 2
    assert [p.name for p in out.parent.iterdir()] == ["competitions.json"]  # no temp file left


def test_failed_sync_keeps_previous_file(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    _seed(s)
    site = tmp_path / "site"
    out = site / "data" / "competitions.json"
    out.parent.mkdir(parents=True)
    out.write_text("previous", encoding="utf-8")
    monkeypatch.setattr(export_mod, "run_sync", lambda settings: {"status": "error", "error": "boom"})
    monkeypatch.setattr(export_mod, "get_settings", lambda: s)

    with pytest.raises(ExportError):
        export(s, out)
    assert main(["--site-dir", str(site)]) == 1
    assert out.read_text(encoding="utf-8") == "previous"


def test_main_builds_site_folder_in_static_mode(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    _seed(s)
    site = tmp_path / "site"
    monkeypatch.setattr(export_mod, "get_settings", lambda: s)

    assert main(["--site-dir", str(site), "--no-sync"]) == 0
    assert len(json.loads((site / "data" / "competitions.json").read_text(encoding="utf-8"))["competitions"]) == 2
    for name in ("index.html", "app.js", "core.js", "store.js", "style.css", "theme.css"):
        assert (site / name).is_file(), name
    assert '"static"' in (site / "config.js").read_text(encoding="utf-8")
    # The repository copy stays in server mode for the local FastAPI version.
    assert '"server"' in (export_mod.STATIC_DIR / "config.js").read_text(encoding="utf-8")


def test_export_without_any_successful_sync_fails(tmp_path):
    s = _settings(tmp_path)
    _seed(s, with_sync=False)
    out = tmp_path / "competitions.json"
    with pytest.raises(ExportError):
        export(s, out, sync=False)
    assert not out.exists()


def _add_recent_request(settings: Settings, status: str) -> None:
    conn = connect(settings.db_path)
    recent = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    conn.execute(
        "INSERT INTO sync_runs (started_at, finished_at, status, requests_made) VALUES (?, ?, ?, 1)",
        (recent, recent, status),
    )
    conn.commit()
    conn.close()


def test_a_fetch_too_soon_builds_the_site_from_stored_data(tmp_path):
    """Running the job again (by hand, or a re-run) must not send another request."""
    s = _settings(tmp_path)
    _seed(s)
    _add_recent_request(s, "error")
    out = tmp_path / "site" / "data" / "competitions.json"
    data = export(s, out)  # the test has no network: a request would fail the test
    assert data["generated_at"] == "2026-11-14T23:31:00+00:00"
    assert [c["id"] for c in json.loads(out.read_text(encoding="utf-8"))["competitions"]] == [10, 20]


def test_a_fetch_too_soon_without_stored_data_fails(tmp_path):
    s = _settings(tmp_path)
    init_db(s.db_path)
    _add_recent_request(s, "error")
    out = tmp_path / "site" / "data" / "competitions.json"
    with pytest.raises(ExportError):
        export(s, out)
    assert not out.exists()
