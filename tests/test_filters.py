from datetime import UTC, date, datetime

from app.filters import (
    Criteria,
    CompetitionView,
    apply_filters,
    build_view,
    duration_days,
    registration_status,
)
from app.geo.distance import Point

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
HOME = Point(60.1699, 24.9384)  # Helsinki


def row(**kw):
    base = {
        "id": 1,
        "name": "Test",
        "date_start": "2026-12-01",
        "date_end": "2026-12-01",
        "lat": 60.2,
        "lng": 24.9,
    }
    base.update(kw)
    return base


def view(**kw):
    return build_view(row(**kw), NOW, HOME)


# ------------------------------------------------------------- derived fields


def test_registration_status_from_window():
    w = dict(reg_start="2026-11-01T12:00:00+02:00", reg_end="2026-11-20T21:00:00+02:00")
    assert registration_status(w, NOW) == "open"
    assert registration_status({**w, "reg_start": "2026-11-12T12:00:00+02:00"}, NOW) == "not_yet_open"
    assert registration_status({**w, "reg_end": "2026-11-10T12:00:00+02:00"}, NOW) == "closed"


def test_registration_status_without_window_is_unknown():
    """The API cannot tell "no registration" from "open without limits": both are unknown."""
    assert registration_status({}, NOW) == "unknown"
    assert registration_status({"reg_start": None, "reg_end": None}, NOW) == "unknown"


def test_duration_days():
    assert duration_days({"date_start": "2026-12-01", "date_end": "2026-12-01"}) == 1
    assert duration_days({"date_start": "2026-12-01", "date_end": "2026-12-03"}) == 3
    assert duration_days({"date_start": "2026-12-01", "date_end": None}) is None


def test_view_distance():
    v = build_view(row(), NOW, HOME)
    assert v.distance_km is not None and v.distance_km < 10
    assert v.distance_kind == "straight_line" and v.straight_km == v.distance_km


def test_view_carries_the_pdga_tier():
    assert view(pdga_tier="C").pdga_tier == "C"
    assert view().pdga_tier is None


def test_view_has_only_fields_the_metrix_api_can_fill():
    """Divisions, eligibility, SFL, capacity and type are gone with the switch to the API."""
    fields = set(CompetitionView.__dataclass_fields__)
    for gone in ("divisions", "division_details", "eligibility", "is_sfl", "sfl_license_required",
                 "max_players", "full_status", "type_code", "type_name", "area", "reg_source"):
        assert gone not in fields, gone


def test_view_without_home_has_no_distance():
    assert build_view(row(), NOW, None).distance_km is None


# ------------------------------------------------------------- filters


def test_sorted_by_distance():
    far = view(id=2, lat=65.0, lng=25.5)
    near = view(id=3)
    res = apply_filters([far, near], Criteria())
    assert [v.id for v in res.items] == [3, 2]


def test_duration_filter_excludes_unknown():
    one = view(id=1)
    two = view(id=2, date_end="2026-12-02")
    unk = view(id=3, date_end=None)
    res = apply_filters([one, two, unk], Criteria(min_days=2, max_days=3))
    assert [v.id for v in res.items] == [2]
    assert res.excluded_unknown["duration"] == 1


def test_max_km_filter():
    near = view(id=1)
    far = view(id=2, lat=65.0, lng=25.5)
    assert [v.id for v in apply_filters([near, far], Criteria(max_km=100)).items] == [1]


def test_registration_filter_counts_unknown():
    open_ = view(id=1, reg_end="2026-11-20T21:00:00+02:00")
    closed = view(id=2, reg_start="2026-10-01T00:00:00+03:00", reg_end="2026-10-02T00:00:00+03:00")
    none_ = view(id=3)
    r = apply_filters([open_, closed, none_], Criteria(registration="open"))
    assert [v.id for v in r.items] == [1]
    assert r.excluded_unknown["registration"] == 1
    r = apply_filters([open_, closed, none_], Criteria(registration="not_open"))
    assert [v.id for v in r.items] == [2]


def test_date_range_filters_on_start_date():
    started_earlier = view(id=1, date_start="2026-11-10", date_end="2026-11-12")
    inside = view(id=2, date_start="2026-11-20", date_end="2026-11-20")
    later = view(id=3, date_start="2027-06-01", date_end="2027-06-01")
    res = apply_filters([started_earlier, inside, later], Criteria(date_from=date(2026, 11, 11), date_to=date(2027, 5, 11)))
    assert [v.id for v in res.items] == [2]


def test_weekends_only():
    sat = view(id=1, date_start="2026-11-14", date_end="2026-11-14")  # Saturday
    wed = view(id=2, date_start="2026-11-18", date_end="2026-11-18")  # Wednesday
    fri_sat = view(id=3, date_start="2026-11-20", date_end="2026-11-21")  # Fri-Sat
    sun = view(id=4, date_start="2026-11-22", date_end=None)  # Sunday, end unknown
    res = apply_filters([sat, wed, fri_sat, sun], Criteria(weekends_only=True))
    assert sorted(v.id for v in res.items) == [1, 3, 4]


def test_hidden_series_parents_excluded_by_default():
    parent = view(id=1, hidden_reason="series_parent")
    child = view(id=2)
    assert [v.id for v in apply_filters([parent, child], Criteria()).items] == [2]
    assert len(apply_filters([parent, child], Criteria(include_hidden=True)).items) == 2


def test_registration_status_partial_window():
    assert registration_status({"reg_end": "2026-11-20T10:00:00+02:00"}, NOW) == "open"
    assert registration_status({"reg_end": "2026-11-10T10:00:00+02:00"}, NOW) == "closed"
    assert registration_status({"reg_start": "2026-11-20T10:00:00+02:00"}, NOW) == "not_yet_open"
    assert registration_status({"reg_start": "2026-11-01T10:00:00+02:00"}, NOW) == "open"


def test_registration_status_at_the_exact_bounds():
    at = "2026-11-11T14:00:00+02:00"  # == NOW
    assert registration_status({"reg_start": at}, NOW) == "open"  # opens at that moment
    assert registration_status({"reg_end": at}, NOW) == "open"  # closes right after it
    assert registration_status({"reg_end": "2026-11-11T13:59:59+02:00"}, NOW) == "closed"
    assert registration_status({"reg_start": "2026-11-11T14:00:01+02:00"}, NOW) == "not_yet_open"


def day(d: str, offset: str = "+02:00") -> str:
    """A bound Metrix gives without a time: the whole day."""
    return f"{d}T00:00:00{offset}/{d}T23:59:59{offset}"


def test_a_bound_known_only_to_the_day_decides_before_and_after_that_day():
    # NOW is 11.11. at 14:00 in Helsinki.
    assert registration_status({"reg_end": day("2026-11-12")}, NOW) == "open"
    assert registration_status({"reg_end": day("2026-11-11")}, NOW) == "unknown"  # closes some time today
    assert registration_status({"reg_end": day("2026-11-10")}, NOW) == "closed"
    assert registration_status({"reg_start": day("2026-11-12")}, NOW) == "not_yet_open"
    assert registration_status({"reg_start": day("2026-11-11")}, NOW) == "unknown"  # opens some time today
    assert registration_status({"reg_start": day("2026-11-10")}, NOW) == "open"
    w = {"reg_start": day("2026-11-01"), "reg_end": day("2026-11-11")}
    assert registration_status(w, NOW) == "unknown"
    assert registration_status(w, datetime(2026, 11, 11, 22, 0, tzinfo=UTC)) == "closed"  # 12.11. in Helsinki


def test_a_bound_without_a_known_time_zone_is_undecided_at_every_offset():
    end = "2026-11-11T20:00:00+14:00/2026-11-11T20:00:00-12:00"  # 11.11. 06:00 to 12.11. 08:00 UTC
    assert registration_status({"reg_end": end}, datetime(2026, 11, 11, 5, 59, tzinfo=UTC)) == "open"
    assert registration_status({"reg_end": end}, NOW) == "unknown"
    assert registration_status({"reg_end": end}, datetime(2026, 11, 12, 8, 1, tzinfo=UTC)) == "closed"


def test_an_unreadable_bound_never_reads_as_open():
    assert registration_status({"reg_start": "../.."}, NOW) == "unknown"
    assert registration_status({"reg_end": "../.."}, NOW) == "unknown"
    assert registration_status({"reg_start": "2026-11-01T10:00:00+02:00", "reg_end": "../.."}, NOW) == "unknown"
    # A bound that can be read still decides when it is enough on its own.
    assert registration_status({"reg_start": "2026-11-20T10:00:00+02:00", "reg_end": "../.."}, NOW) == "not_yet_open"
    assert registration_status({"reg_start": "../..", "reg_end": "2026-11-10T10:00:00+02:00"}, NOW) == "closed"


def test_an_undecided_status_is_left_out_by_the_registration_filters_and_counted():
    undecided = view(id=1, reg_end=day("2026-11-11"))
    open_ = view(id=2, reg_end=day("2026-11-12"))
    closed = view(id=3, reg_end=day("2026-11-10"))
    assert undecided.registration_status == "unknown"
    for choice, kept in (("open", [2]), ("not_open", [3])):
        r = apply_filters([undecided, open_, closed], Criteria(registration=choice))
        assert [v.id for v in r.items] == kept and r.excluded_unknown["registration"] == 1
    assert len(apply_filters([undecided, open_, closed], Criteria()).items) == 3
    assert undecided.reg_end == day("2026-11-11")  # the view passes the bound on as it is


def test_coordinates_outside_finland_flagged():
    assert view(lat=40.26, lng=-82.73).coords_suspicious is True
    assert view().coords_suspicious is False
    assert view(lat=60.1, lng=19.9).coords_suspicious is False  # Åland


def test_impossible_coordinates_give_an_unknown_distance():
    """Such a row must not take the whole list down; core.js shows the same row the same way."""
    for lat, lng in [(6123456.0, 25.0), (61.5, 2345678.0), (-90.5, 25.0), (61.5, -180.5)]:
        v = view(lat=lat, lng=lng)
        assert (v.distance_km, v.distance_kind, v.straight_km, v.drive_minutes) == (None, None, None, None)
        assert v.coords_suspicious is True and (v.lat, v.lng) == (lat, lng)


def test_impossible_coordinates_are_not_sent_to_the_distance_provider():
    class Provider:
        kind = "driving"
        calls = 0

        def distance_km(self, origin, dest):
            Provider.calls += 1
            return 10.0

    v = build_view(row(lat=6123456.0, lng=25.0), NOW, HOME, provider=Provider())
    assert v.distance_km is None and Provider.calls == 0


def test_series_filter_and_summary():
    from app.filters import summarize_series

    a = view(id=1, name="S → 1", parent_name="S", date_start="2026-12-01", date_end="2026-12-01")
    b = view(id=2, name="S → 2", parent_name="S", date_start="2026-12-08", date_end="2026-12-08", lat=None, lng=None)
    c = view(id=3, name="Other")
    res = apply_filters([a, b, c], Criteria(series="S"))
    assert sorted(v.id for v in res.items) == [1, 2]
    summary = summarize_series(res.items, {"S": {"id": 99, "url": "u"}})
    assert len(summary) == 1
    s = summary[0]
    assert s["count"] == 2 and s["parent_id"] == 99
    assert s["first_date"] == "2026-12-01" and s["last_date"] == "2026-12-08"
    assert s["next"]["id"] == 1 and s["unlocated"] == 1
    assert "is_sfl" not in s


def test_unlocated_competition_has_no_distance_and_is_counted():
    v = view(id=1, lat=None, lng=None)
    assert v.distance_km is None and v.location_source is None
    res = apply_filters([v], Criteria(max_km=100))
    assert res.items == [] and res.excluded_unknown == {"registration": 0, "duration": 0, "distance": 1}
