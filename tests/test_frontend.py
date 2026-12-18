"""Cheap checks that the page script and the page still fit together.

There are no browser tests. These catch the likeliest breakage after a feature is removed:
the script looking up an element that is no longer on the page (which stops the whole
script) and a syntax error. They also guard the rule that the browser never talks to
Metrix and never sees the Integration code, and that the public look names the site and
credits Metrix.
"""

import re
import shutil
import struct
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
APP = (STATIC / "app.js").read_text(encoding="utf-8")
HTML_IDS = set(re.findall(r'\bid="([^"]+)"', HTML))
OWN_FILES = [p for p in STATIC.rglob("*") if p.is_file() and "vendor" not in p.parts]

# Elements without an end tag.
VOID_ELEMENTS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class PageOutline(HTMLParser):
    """The page's h1 headings and links, each with the elements it sits in."""

    def __init__(self, html):
        super().__init__()
        self.open = []  # (tag, classes) of the elements open at this point
        self.headings = []  # (text, enclosing elements)
        self.links = []  # (href, enclosing elements)
        self._heading = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a":
            self.links.append((attributes.get("href"), list(self.open)))
        if tag == "h1":
            self._heading = ([], list(self.open))
        if tag not in VOID_ELEMENTS:
            self.open.append((tag, set((attributes.get("class") or "").split())))

    def handle_endtag(self, tag):
        if tag in VOID_ELEMENTS or tag not in (t for t, _ in self.open):
            return
        while self.open.pop()[0] != tag:
            pass
        if tag == "h1" and self._heading:
            parts, enclosing = self._heading
            self.headings.append((" ".join("".join(parts).split()), enclosing))
            self._heading = None

    def handle_data(self, data):
        if self._heading:
            self._heading[0].append(data)


def inside(enclosing, *, tag=None, cls=None):
    return any(t == tag or cls in classes for t, classes in enclosing)


PAGE = PageOutline(HTML)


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
@pytest.mark.parametrize(
    "name", ["app.js", "core.js", "venues.js", "panel-nav.js", "date-presets.js", "store.js", "theme-init.js", "config.js"]
)
def test_scripts_parse(name):
    proc = subprocess.run(["node", "--check", str(STATIC / name)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr


def test_the_modules_the_script_uses_load_before_it():
    scripts = re.findall(r'<script src="([^"]+)"', HTML)
    for module in ("core.js", "venues.js", "panel-nav.js", "date-presets.js", "store.js"):
        assert module in scripts, module
        assert scripts.index(module) < scripts.index("app.js"), module


def test_the_modules_load_after_the_modules_they_use():
    # A module's factory gets the modules it uses when it loads (root.Core, root.Venues).
    scripts = re.findall(r'<script src="([^"]+)"', HTML)
    for module, uses in (
        ("venues.js", "core.js"),
        ("date-presets.js", "core.js"),
        ("store.js", "core.js"),
        ("panel-nav.js", "venues.js"),
    ):
        assert scripts.index(uses) < scripts.index(module), (module, uses)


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


def test_the_site_title_is_outside_the_top_bar_that_the_public_look_hides():
    # The disc look, the only one of the public site, hides .topbar (theme.css).
    titles = [text for text, enclosing in PAGE.headings if not inside(enclosing, cls="topbar")]
    assert titles == ["Frisbeegolfkilpailut kartalla"]


def test_disc_golf_metrix_is_credited_with_a_link_on_the_main_view():
    # Metrix lets the site use its data on condition that the site credits Metrix. The About
    # dialog needs a click, and the public look hides the top bar.
    hrefs = [
        href for href, enclosing in PAGE.links
        if not inside(enclosing, tag="dialog") and not inside(enclosing, cls="topbar")
    ]
    assert "https://discgolfmetrix.com" in hrefs


def test_the_map_credits_disc_golf_metrix_in_both_versions():
    # A text check: it sees a version condition only on the same line as the credit.
    credits = [line for line in APP.splitlines()
               if "attribution" in line.lower() and "https://discgolfmetrix.com" in line]
    assert credits
    assert not [line for line in credits if "STATIC_SITE" in line]


def meta(attr, key):
    m = re.search(rf'<meta {attr}="{re.escape(key)}" content="([^"]*)">', HTML)
    return m.group(1) if m else None


def test_a_shared_link_gets_a_title_a_description_and_a_language():
    description = meta("name", "description")
    assert description
    assert meta("property", "og:description") == description
    assert meta("property", "og:title") == "Frisbeegolfkilpailut kartalla"
    assert meta("property", "og:locale") == "fi_FI"


def test_the_link_preview_image_is_a_small_1200_by_630_png():
    # The size Facebook, WhatsApp and Discord show as a large preview.
    data = (STATIC / "og.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (1200, 630)  # width and height from the IHDR chunk
    assert len(data) < 1_000_000


def test_a_shared_link_gets_the_site_address_and_the_preview_image():
    # Chat apps and social media fetch the preview image only from a full address.
    assert meta("property", "og:url") == "https://frisbeegolfkisat.fi/"
    assert meta("property", "og:image") == "https://frisbeegolfkisat.fi/og.png"
    assert meta("property", "og:image:width") == "1200"
    assert meta("property", "og:image:height") == "630"
    assert meta("property", "og:image:alt")
