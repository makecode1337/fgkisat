from pathlib import Path

import pytest

from app.metrix.locate import CourseRegistry, nominatim_queries, resolve

FIX = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("text", [
    "<html>busy</html>", "", "null", "{}", '{"error": "busy"}', '{"courses": []}', "[]", '{"courses": "x"}',
])
def test_text_that_is_not_a_registry_is_refused(text):
    with pytest.raises(ValueError):
        CourseRegistry.from_json(text)


def test_a_registry_may_be_a_bare_list():
    assert len(CourseRegistry.from_json('[{"ID": "1", "Fullname": "Rata", "X": "60.1", "Y": "24.9"}]')) == 1


@pytest.fixture(scope="module")
def registry():
    return CourseRegistry.from_json((FIX / "courses_fi_subset.json").read_text(encoding="utf-8"))


def fake_geocode(table):
    calls = []

    def fn(q):
        calls.append(q)
        return table.get(q, [])

    fn.calls = calls
    return fn


def hit(lat, lon, cat="leisure", name="X"):
    return {"lat": str(lat), "lon": str(lon), "category": cat, "display_name": name}


def test_registry_exact_match_with_coordinates(registry):
    loc = resolve("Puolarmaarin frisbeegolfrata → Puolarmaarin LED-rata", registry, None)
    assert loc.source == "course_registry"
    assert loc.lat == pytest.approx(60.1766, abs=1e-3)


def test_registry_match_is_case_and_space_insensitive(registry):
    assert resolve("  puolarmaarin  frisbeegolfrata → puolarmaarin led-rata ", registry, None) is not None


def test_registry_without_coords_uses_city_for_nominatim(registry):
    g = fake_geocode({"Sompion koulu, Kerava": [hit(60.40, 25.10, "amenity", "Sompion koulu, Kerava")]})
    loc = resolve("Sompion koulu", registry, g)
    assert loc.source == "nominatim"
    assert g.calls[0] == "Sompion koulu, Kerava"


def test_nominatim_requires_exactly_one_result():
    g = fake_geocode({"Sibeliuksenpuisto": [hit(61, 24), hit(60.4, 26.9)]})
    assert resolve("Sibeliuksenpuisto", None, g) is None


def test_nominatim_rejects_non_venue_category():
    g = fake_geocode({"Kauttua": [hit(61.1, 22.1, "place")]})
    assert resolve("Kauttua", None, g) is None


def test_nominatim_tries_comma_parts_longest_first():
    g = fake_geocode({"Joensuu Areena": [hit(62.6, 29.75, "leisure", "Joensuu Areena")]})
    loc = resolve("Joensuu Areena, Nurmi 1", None, g)
    assert loc.source == "nominatim"
    assert g.calls[:2] == ["Joensuu Areena, Nurmi 1", "Joensuu Areena"]


def test_ignored_venues_are_not_looked_up():
    g = fake_geocode({})
    assert resolve("TBA", None, g) is None
    assert resolve("", None, g) is None
    assert g.calls == []


def test_queries_skip_short_or_numeric_parts():
    qs = nominatim_queries("Puttirata 2 x 20 väylää, Rantakylän urheiluhalli, 12", None)
    assert "12" not in qs
    assert qs[1] == "Rantakylän urheiluhalli" or qs[1] == "Puttirata 2 x 20 väylää"


# ------------------------------------------------------------- course id


def test_course_id_with_coordinates_is_metrix_exact_location(registry):
    g = fake_geocode({})
    loc = resolve("Some other text", registry, g, course_id=31150)
    assert loc.source == "course_id"
    assert (loc.lat, loc.lng) == pytest.approx((60.1766, 24.6978), abs=1e-3)
    assert loc.note == "Puolarmaarin frisbeegolfrata → Puolarmaarin LED-rata"
    assert g.calls == []


def test_course_id_without_coordinates_uses_its_city_for_nominatim(registry):
    g = fake_geocode({"Sompion koulu, Kerava": [hit(60.40, 25.10, "amenity", "Sompion koulu, Kerava")]})
    loc = resolve("Sompion koulu", registry, g, course_id=13946)
    assert loc.source == "nominatim"
    assert g.calls[0] == "Sompion koulu, Kerava"


def test_course_id_without_coordinates_and_without_venue_text_uses_the_registry_name(registry):
    g = fake_geocode({"Sompion koulu, Kerava": [hit(60.40, 25.10, "amenity", "Sompion koulu, Kerava")]})
    assert resolve("", registry, g, course_id=13946).source == "nominatim"


def test_unknown_course_id_falls_back_to_the_name(registry):
    loc = resolve("Puolarmaarin frisbeegolfrata → Puolarmaarin LED-rata", registry, None, course_id=99999999)
    assert loc.source == "course_registry"


def test_without_course_id_nothing_changes(registry):
    assert resolve("Talin frisbeegolfpuisto → 18-Par 58", registry, None).source == "course_registry"
    assert resolve("Talin frisbeegolfpuisto → 18-Par 58", registry, None, course_id=None).source == "course_registry"


def test_course_id_without_registry_uses_name_path():
    g = fake_geocode({"Kaupunkipuisto": [hit(61.0, 25.0, "leisure", "Kaupunkipuisto")]})
    assert resolve("Kaupunkipuisto", None, g, course_id=64).source == "nominatim"


def test_registry_rows_with_bad_values_are_ignored():
    reg = CourseRegistry([
        {"ID": "abc", "Fullname": "Kenttä A", "X": "60.1", "Y": "24.1"},
        {"ID": None, "Fullname": "Kenttä B", "X": "nan", "Y": "24.1"},
        {"ID": "7", "Fullname": "", "X": "x", "Y": "y"},
        "not a dict",
        {"ID": "8", "Fullname": "Kenttä C", "X": "61.5", "Y": "23.7"},
    ])
    assert reg.by_id(7) is not None and reg.by_id(7).lat is None
    assert reg.by_id(8).lat == 61.5
    assert reg.by_id(None) is None and reg.by_id(123) is None
    assert resolve("Kenttä A", reg, None).source == "course_registry"
    assert resolve("Kenttä B", reg, None) is None
    assert resolve("", reg, None, course_id=7) is None


@pytest.mark.parametrize(
    ("x", "y"),
    [("6123456", "25.0"), ("61.5", "2345678"), ("-91", "25.0"), ("61.5", "180.5"), ("inf", "25.0")],
)
def test_registry_coordinates_off_the_globe_are_not_a_location(x, y):
    """A typing error such as a projected or shifted value is not a place: the course has no
    coordinates, and the name or Nominatim may still find it."""
    reg = CourseRegistry([{"ID": "9", "Fullname": "Kenttä D", "City": "Tampere", "X": x, "Y": y}])
    assert reg.by_id(9).lat is None and reg.by_id(9).lng is None
    assert resolve("Kenttä D", reg, None, course_id=9) is None
    g = fake_geocode({"Kenttä D, Tampere": [hit(61.5, 23.76, "leisure", "Kenttä D")]})
    assert resolve("Kenttä D", reg, g, course_id=9).source == "nominatim"


def test_registry_coordinates_outside_finland_are_kept():
    """Possible coordinates abroad are Metrix's data: they are kept and the site warns about them."""
    reg = CourseRegistry([{"ID": "10", "Fullname": "Kenttä E", "X": "40.4168", "Y": "-3.7038"}])
    assert (reg.by_id(10).lat, reg.by_id(10).lng) == (40.4168, -3.7038)


@pytest.mark.parametrize(
    "result",
    [
        {"lat": "not a number", "lon": "25.0", "category": "leisure"},
        {"lon": "25.0", "category": "leisure"},
        {"lat": "nan", "lon": "25.0", "category": "leisure"},
        {"lat": "48.85", "lon": "2.35", "category": "leisure"},  # Paris: a name match abroad
    ],
    ids=["text", "missing", "nan", "abroad"],
)
def test_unusable_nominatim_coordinates_give_no_location(result):
    g = fake_geocode({"Puisto": [result]})
    assert resolve("Puisto", None, g) is None
