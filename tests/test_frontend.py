"""Cheap checks that the page script and the page still fit together.

There are no browser tests. These catch the likeliest breakage after a feature is removed:
the script looking up an element that is no longer on the page (which stops the whole
script) and a syntax error. They also guard the rule that the browser never talks to
Metrix and never sees the Integration code.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
APP = (STATIC / "app.js").read_text(encoding="utf-8")
HTML_IDS = set(re.findall(r'\bid="([^"]+)"', HTML))
OWN_FILES = [p for p in STATIC.rglob("*") if p.is_file() and "vendor" not in p.parts]


def test_ids_used_by_the_script_exist_on_the_page():
    refs = set(re.findall(r"""["'`]#([A-Za-z][\w-]*)""", APP))
    assert len(refs) > 20  # the pattern still finds the lookups
    missing = []
    for ref in sorted(refs):
        if ref.endswith("-"):  # a prefix completed at run time, e.g. "#tab-" + name
            if not any(i.startswith(ref) for i in HTML_IDS):
                missing.append(ref + "*")
        elif ref not in HTML_IDS:
            missing.append(ref)
    assert missing == []


def test_map_container_exists():
    assert 'L.map("map"' in APP and "map" in HTML_IDS


def test_radio_groups_used_by_the_script_exist_on_the_page():
    names = set(re.findall(r"name=(f-[\w-]+)", APP))
    assert names
    for name in names:
        assert f'name="{name}"' in HTML, name


def test_removed_features_are_gone_from_the_page():
    for gone in ('data-key="profile"', 'data-key="divisions"', 'data-key="sfl"', "f-hide-full", "f-elig", "div-list"):
        assert gone not in HTML, gone


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
@pytest.mark.parametrize("name", ["app.js", "core.js", "store.js", "theme-init.js", "config.js"])
def test_scripts_parse(name):
    proc = subprocess.run(["node", "--check", str(STATIC / name)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("path", OWN_FILES, ids=lambda p: str(p.relative_to(STATIC)))
def test_site_files_never_call_the_metrix_api(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    for needle in ("api.php", "code=", "METRIX_INTEGRATION_CODE", "integration_code"):
        assert needle not in text, needle


def test_content_security_policy_keeps_the_browser_away_from_metrix():
    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', HTML).group(1)
    directives = {d.split()[0]: d.split()[1:] for d in (x.strip() for x in policy.split(";")) if d}
    assert directives["connect-src"] == ["'self'", "https://nominatim.openstreetmap.org"]
    assert directives["script-src"] == ["'self'"]  # no inline scripts, no eval
    assert "discgolfmetrix" not in policy


def test_content_security_policy_stays_strict():
    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', HTML).group(1)
    directives = {d.split()[0]: d.split()[1:] for d in (x.strip() for x in policy.split(";")) if d}
    assert directives["default-src"] == ["'self'"]
    assert directives["object-src"] == ["'none'"]
    assert directives["base-uri"] == ["'none'"]
    assert directives["form-action"] == ["'self'"]
    assert directives["img-src"] == ["'self'", "data:", "https://tile.openstreetmap.org"]
    assert "'unsafe-eval'" not in policy


def test_no_separator_before_a_value_that_may_be_empty():
    """No "2.12.2026 · " ending in a dot: competitions without a course name are common."""
    assert re.findall(r'· \$\{esc\([^)]*\|\| ""\)\}', APP) == []
