import json
from datetime import date, datetime, timedelta

import pytest

from app.metrix.api import (
    MAX_RANGE_DAYS,
    REQUIRED_KEYS,
    fetch_competitions,
    parse_competitions,
    redact,
)
from app.metrix.client import FetchError
from app.metrix.parsers import ParseError
from tests.conftest import FIXTURES, TEST_CODE, make_settings

TEXT = (FIXTURES / "api_competitions.json").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def parsed():
    return parse_competitions(TEXT)


@pytest.fixture(scope="module")
def by_id(parsed):
    return {c.id: c for c in parsed.competitions}


def raw_rows():
    return json.loads(TEXT)["Competitions"]


def doc(rows, errors=()):
    return json.dumps({"Competitions": rows, "Errors": list(errors)})


# ----------------------------------------------------------------- fields


def test_plain_row_fields(by_id):
    c = by_id[9100001]
    assert c.name == "Talin talvikisa" and c.parent_name is None and c.parent_id is None
    assert (c.date_start, c.date_end, c.start_time) == (date(2027, 1, 23), date(2027, 1, 23), "10:00")
    assert c.course_name == "Talin frisbeegolfpuisto → 18-Par 58" and c.course_id == 64
    assert c.registered_players == 12 and c.pdga_tier is None
    assert c.comment == "Sauna & kahvi kisan jälkeen"
    assert c.warnings == ()


def test_multi_day_and_pdga_tier(by_id):
    c = by_id[9100002]
    assert (c.date_start, c.date_end) == (date(2027, 6, 12), date(2027, 6, 13))
    assert c.pdga_tier == "C" and c.registered_players == 0


def test_child_dates_fall_back_to_the_event_date(by_id):
    c = by_id[9100011]
    assert (c.date_start, c.date_end) == (date(2027, 1, 16), date(2027, 1, 16))
    assert c.parent_id == 9100010 and c.parent_name == "Talviliiga 2027"
    assert c.name == "Talviliiga 2027 → 1. osakilpailu"


def test_parent_name_is_the_part_before_the_first_arrow(by_id):
    c = by_id[9100032]
    assert c.name == "Kevätsarja 2027 → Avauskisa → Kierros 1"
    assert c.parent_name == "Kevätsarja 2027"


def test_missing_values_stay_unknown(by_id):
    c = by_id[9100070]
    assert c.course_name == "" and c.course_id is None
    assert c.reg_start is None and c.reg_end is None
    assert by_id[9100080].name == ""
    assert by_id[9100010].start_time == "00:00"


# ----------------------------------------------------------- registration


def test_registration_window_in_winter_and_summer_time(by_id):
    winter = by_id[9100001]
    assert winter.reg_start == "2027-01-10T18:00:00+02:00"
    assert winter.reg_end == "2027-01-21T21:00:00+02:00"
    summer = by_id[9100002]
    assert summer.reg_end == "2027-06-10T23:59:00+03:00"  # Finnish summer time


def test_registration_end_only(by_id):
    c = by_id[9100020]
    assert c.reg_start is None
    assert c.reg_end == "2027-02-18T18:00:00+02:00"


# Nothing is assumed: a bound Metrix gives only roughly is stored as the interval it
# certainly lies in ("earliest/latest"), and the status stays unknown within it.


def test_registration_start_without_time_is_the_whole_day(by_id):
    c = by_id[9100012]
    assert c.reg_start == "2027-02-08T00:00:00+02:00/2027-02-08T23:59:59+02:00"
    assert c.warnings == ()


def test_registration_end_without_time_is_the_whole_day(by_id):
    c = by_id[9100061]
    assert c.reg_end == "2027-04-15T00:00:00+03:00/2027-04-15T23:59:59+03:00"
    assert c.warnings == ()


def test_missing_time_zone_spans_every_offset_and_warns_once(by_id):
    """The same clock time from UTC+14 to UTC-12: no zone is guessed, Helsinki included."""
    c = by_id[9100060]
    assert c.reg_start == "2027-03-01T10:00:00+14:00/2027-03-01T10:00:00-12:00"
    assert c.reg_end == "2027-04-08T22:00:00+14:00/2027-04-08T22:00:00-12:00"
    assert c.warnings == ("registration time zone missing",)


def test_unknown_time_zone_spans_every_offset(by_id):
    c = by_id[9100062]
    assert c.reg_start == "2027-04-01T10:00:00+14:00/2027-04-01T10:00:00-12:00"
    assert c.reg_end == "2027-04-20T20:00:00+14:00/2027-04-20T20:00:00-12:00"
    assert c.warnings == ("unknown registration time zone 'Mars/Olympus'",)


def test_missing_time_and_time_zone_span_the_day_at_every_offset():
    row = dict(raw_rows()[0], RegistrationEndTime=None, RegistrationTimezone="")
    c = parse_competitions(doc([row])).competitions[0]
    assert c.reg_end == "2027-01-21T00:00:00+14:00/2027-01-21T23:59:59-12:00"


def test_only_a_time_zone_means_no_window_and_no_warning(by_id):
    c = by_id[9100050]
    assert c.reg_start is None and c.reg_end is None and c.warnings == ()


def test_no_registration_dates_mean_no_window_even_without_a_time_zone():
    row = dict(raw_rows()[0], RegistrationStartDate=None, RegistrationStartTime=None, RegistrationEndDate="",
               RegistrationEndTime="", RegistrationTimezone=None)
    c = parse_competitions(doc([row])).competitions[0]
    assert c.reg_start is None and c.reg_end is None and c.warnings == ()


def test_invalid_registration_time_keeps_only_the_day():
    row = dict(raw_rows()[0], RegistrationEndTime="25:99")
    c = parse_competitions(doc([row])).competitions[0]
    assert c.reg_start == "2027-01-10T18:00:00+02:00"
    assert c.reg_end == "2027-01-21T00:00:00+02:00/2027-01-21T23:59:59+02:00"
    assert c.warnings == ("invalid registration end time",)


def test_invalid_registration_date_is_not_known_at_all():
    """Metrix gives the bound but it cannot be read: it exists, so the window is not "none"."""
    row = dict(raw_rows()[0], RegistrationStartDate="2027-13-45")
    c = parse_competitions(doc([row])).competitions[0]
    assert c.reg_start == "../.."
    assert c.reg_end == "2027-01-21T21:00:00+02:00"
    assert c.warnings == ("invalid registration start date",)


# ------------------------------------------------------------- visibility


def test_only_public_rows_are_kept(parsed):
    assert parsed.total_rows == 29
    assert parsed.dropped_not_public == 2
    ids = {c.id for c in parsed.competitions}
    assert 9100090 not in ids and 9100091 not in ids
    assert all("MUST NOT LEAK" not in (c.name + c.comment) for c in parsed.competitions)


def test_missing_or_null_visibility_is_not_public():
    rows = [dict(raw_rows()[0], Visibility=v) for v in (None, "", "PUBLIC", " public")]
    res = parse_competitions(doc(rows))
    assert res.competitions == [] and res.dropped_not_public == 4


# ----------------------------------------------------------------- errors


def test_api_error_is_a_fetch_error():
    with pytest.raises(FetchError, match="Code parameter is missing"):
        parse_competitions('{"Errors":["Code parameter is missing"]}')


def test_api_error_message_is_redacted():
    with pytest.raises(FetchError) as e:
        parse_competitions(json.dumps({"Errors": [f"Invalid code {TEST_CODE}"]}), TEST_CODE)
    assert TEST_CODE not in str(e.value) and "***" in str(e.value)


@pytest.mark.parametrize("text", ["", "<html>busy</html>", "[]", '"x"', '{"Errors":[]}', '{"Competitions":{}}'])
def test_unexpected_response_is_a_parse_error(text):
    with pytest.raises(ParseError):
        parse_competitions(text)


@pytest.mark.parametrize("key", sorted(REQUIRED_KEYS))
def test_missing_key_is_a_parse_error(key):
    rows = raw_rows()
    del rows[5][key]
    with pytest.raises(ParseError, match=key):
        parse_competitions(doc(rows))


def test_rows_without_id_or_date_are_skipped():
    rows = raw_rows()[:3]
    rows[0] = dict(rows[0], ID=None)
    rows[1] = dict(rows[1], Date="12/06/27")
    res = parse_competitions(doc(rows))
    assert [c.id for c in res.competitions] == [9100010]
    assert res.skipped_invalid == 2


def test_end_before_start_is_clamped_with_a_warning():
    row = dict(raw_rows()[0], TourDateEnd="2027-01-01")
    c = parse_competitions(doc([row])).competitions[0]
    assert c.date_end == c.date_start
    assert "end date before start date" in c.warnings


# ------------------------------------------------------------------ fetch


class FakeClient:
    def __init__(self, text=TEXT, error=None):
        self.text, self.error, self.calls = text, error, []

    def get_uncached(self, url, params):
        self.calls.append((url, dict(params)))
        if self.error:
            raise self.error
        return self.text


def test_fetch_sends_the_expected_request(tmp_path):
    client = FakeClient()
    res = fetch_competitions(client, make_settings(tmp_path), date(2027, 1, 8), date(2027, 7, 15))
    assert len(res.competitions) == 27
    assert client.calls == [(
        "https://discgolfmetrix.com/api.php",
        {"content": "competitions", "code": TEST_CODE, "date1": "2027-01-08", "date2": "2027-07-15",
         "country_code": "FI"},
    )]


def test_fetch_without_code_makes_no_request(tmp_path):
    for code in (None, "", "   "):
        client = FakeClient()
        with pytest.raises(FetchError, match="METRIX_INTEGRATION_CODE is not set"):
            fetch_competitions(client, make_settings(tmp_path, metrix_integration_code=code),
                               date(2027, 1, 8), date(2027, 2, 8))
        assert client.calls == []


def test_fetch_rejects_a_period_longer_than_the_api_allows(tmp_path):
    client = FakeClient()
    d1 = date(2027, 1, 1)
    with pytest.raises(ValueError):
        fetch_competitions(client, make_settings(tmp_path), d1, d1 + timedelta(days=MAX_RANGE_DAYS + 1))
    with pytest.raises(ValueError):
        fetch_competitions(client, make_settings(tmp_path), d1, d1 - timedelta(days=1))
    assert client.calls == []
    fetch_competitions(client, make_settings(tmp_path), d1, d1 + timedelta(days=MAX_RANGE_DAYS))


@pytest.mark.parametrize("error", [
    FetchError(f"server said: bad code {TEST_CODE}"),
    ParseError(f"odd {TEST_CODE}"),
])
def test_fetch_errors_are_redacted_and_not_chained(tmp_path, error):
    with pytest.raises(type(error)) as e:
        fetch_competitions(FakeClient(error=error), make_settings(tmp_path), date(2027, 1, 8), date(2027, 2, 8))
    assert TEST_CODE not in str(e.value)
    assert e.value.__cause__ is None and e.value.__context__ is None


def test_fetch_redacts_an_error_response_that_echoes_the_code(tmp_path):
    client = FakeClient(text=json.dumps({"Errors": [f"Unknown code: {TEST_CODE}"]}))
    with pytest.raises(FetchError) as e:
        fetch_competitions(client, make_settings(tmp_path), date(2027, 1, 8), date(2027, 2, 8))
    assert TEST_CODE not in str(e.value)


def test_redact():
    assert redact(f"a {TEST_CODE} b {TEST_CODE}", TEST_CODE) == "a *** b ***"
    assert redact("code=a%2Fb", "a/b") == "code=***"
    assert redact("nothing here", None) == "nothing here"
    assert redact("nothing here", "") == "nothing here"


def test_registration_bounds_are_iso_text_with_an_offset(parsed):
    """Each bound is exact or an "earliest/latest" interval, and every moment has its offset."""
    shapes = set()
    for c in parsed.competitions:
        for bound in (c.reg_start, c.reg_end):
            if bound is None or bound == "../..":
                continue
            moments = [datetime.fromisoformat(p) for p in bound.split("/")]
            assert len(moments) in (1, 2) and all(m.tzinfo is not None for m in moments), bound
            assert moments[0] <= moments[-1], bound
            shapes.add(len(moments))
    assert shapes == {1, 2}  # the fixture has both


@pytest.mark.parametrize("raw", [f"  {TEST_CODE}\n", f"\t{TEST_CODE} "])
def test_whitespace_around_the_code_is_removed_once(tmp_path, raw):
    s = make_settings(tmp_path, metrix_integration_code=raw)
    assert s.metrix_integration_code.get_secret_value() == TEST_CODE


def test_a_blank_code_counts_as_missing(tmp_path):
    assert make_settings(tmp_path, metrix_integration_code="  \n").metrix_integration_code is None


def test_odd_digit_characters_do_not_stop_the_parse():
    """"²".isdigit() is true but int("²") fails: one such value must not stop the whole fetch."""
    rows = raw_rows()
    public = next(r for r in rows if r["Visibility"] == "public")
    public["PlayersCount"] = "²"
    public["CourseID"] = "١٢"  # Arabic-Indic digits
    result = parse_competitions(doc(rows))
    c = next(c for c in result.competitions if c.id == int(public["ID"]))
    assert c.registered_players is None and c.course_id is None
