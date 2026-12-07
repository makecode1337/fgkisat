import pytest

from app.geo.distance import HaversineProvider, Point, haversine_km

HELSINKI = Point(60.1699, 24.9384)
TAMPERE = Point(61.4978, 23.7610)
OULU = Point(65.0121, 25.4651)
STOCKHOLM = Point(59.3293, 18.0686)


def test_zero_distance():
    assert haversine_km(HELSINKI, HELSINKI) == 0.0


def test_helsinki_tampere():
    # Great-circle distance is ~160 km.
    assert haversine_km(HELSINKI, TAMPERE) == pytest.approx(160.4, abs=1.0)


def test_helsinki_oulu():
    assert haversine_km(HELSINKI, OULU) == pytest.approx(539, abs=3)


def test_helsinki_stockholm():
    assert haversine_km(HELSINKI, STOCKHOLM) == pytest.approx(396, abs=3)


def test_symmetric():
    assert haversine_km(HELSINKI, OULU) == pytest.approx(haversine_km(OULU, HELSINKI))


def test_antipodal_does_not_crash():
    d = haversine_km(Point(0, 0), Point(0, 180))
    assert d == pytest.approx(20015, abs=5)


def test_invalid_coordinates_rejected():
    with pytest.raises(ValueError):
        Point(91, 0)
    with pytest.raises(ValueError):
        Point(0, 181)


def test_provider_interface():
    p = HaversineProvider()
    assert p.kind == "straight_line"
    assert p.distance_km(HELSINKI, TAMPERE) == pytest.approx(haversine_km(HELSINKI, TAMPERE))
