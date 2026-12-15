"""Runs the JavaScript parity tests (static/core.js against the Python reference)."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests import parity_vectors

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def vectors():
    return parity_vectors.build_vectors(json.loads(parity_vectors.SNAPSHOT.read_text(encoding="utf-8")))


def test_vectors_cover_all_statuses(vectors):
    """The reference data must exercise every outcome, or the parity test proves little."""
    v = vectors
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


def test_vectors_cover_rough_registration_bounds(vectors):
    """Each edge row with a bound known only roughly is undecided ("unknown") at one of the
    moments and decided at the others, so both sides of every interval are compared."""
    by_now = {  # statuses at parity_vectors.NOWS[0], [1], [2]
        9000017: ["open", "unknown", "closed"],  # end: a day
        9000018: ["unknown", "open", "closed"],  # start: a day
        9000019: ["not_yet_open", "unknown", "unknown"],  # end: unreadable
        9000020: ["open", "open", "unknown"],  # end: no time zone
        9000021: ["unknown", "unknown", "closed"],  # start: unreadable
    }
    seen = set()
    for case in vectors["cases"]:
        i = parity_vectors.NOWS.index(case["now"])
        seen.add(i)
        status = {x["id"]: x["registration_status"] for x in case["views"]}
        for cid, expected in by_now.items():
            assert status[cid] == expected[i], (cid, case["now"])
    assert seen == {0, 1, 2}


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_core_js_matches_python(tmp_path):
    out = tmp_path / "vectors.json"
    assert parity_vectors.main(["--out", str(out)]) == 0
    # The files are named one by one: Node 24 (GitHub's runners) takes a directory argument
    # for a module path and fails, although newer versions accept it.
    files = sorted(str(p) for p in (ROOT / "tests" / "js").glob("*.test.js"))
    assert files, "no JavaScript tests found in tests/js"
    proc = subprocess.run(
        ["node", "--test", *files],
        env={**os.environ, "PARITY_FILE": str(out)},
        capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, proc.stdout[-6000:] + proc.stderr[-2000:]
