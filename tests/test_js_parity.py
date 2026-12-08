"""Runs the JavaScript parity tests (static/core.js against the Python reference)."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests import parity_vectors

ROOT = Path(__file__).resolve().parent.parent


def test_vectors_cover_all_statuses():
    """The reference data must exercise every outcome, or the parity test proves little."""
    data = json.loads(parity_vectors.SNAPSHOT.read_text(encoding="utf-8"))
    v = parity_vectors.build_vectors(data)
    views = [x for c in v["cases"] for x in c["views"]]
    assert {x["registration_status"] for x in views} == {"open", "not_yet_open", "closed", "unknown"}
    assert any(x["pdga_tier"] for x in views)
    assert {x["distance_kind"] for x in views} == {"straight_line", None}
    assert any(x["coords_suspicious"] for x in views)
    # Coordinates off the globe while a home is set: the distance must stay unknown on both sides.
    assert any(x["lat"] is not None and x["distance_km"] is None for c in v["cases"] if c["home"] for x in c["views"])
    for key in ("registration", "duration", "distance"):
        assert any(f["excluded_unknown"][key] for c in v["cases"] for f in c["filters"]), key
    assert any(f["series"] for c in v["cases"] for f in c["filters"])


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_core_js_matches_python(tmp_path):
    out = tmp_path / "vectors.json"
    assert parity_vectors.main(["--out", str(out)]) == 0
    proc = subprocess.run(
        ["node", "--test", str(ROOT / "tests" / "js")],
        env={**os.environ, "PARITY_FILE": str(out)},
        capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, proc.stdout[-6000:] + proc.stderr[-2000:]
