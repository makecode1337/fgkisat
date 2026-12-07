from app.metrix.parsers import clean_text, split_series_name


def test_split_series_name():
    assert split_series_name("A → B → C") == ("A", "B → C")
    assert split_series_name("Plain") == (None, "Plain")
    assert split_series_name("") == (None, "")


def test_clean_text_decodes_entities_and_whitespace():
    assert clean_text("Sarja &rarr;  1.\n kierros ") == "Sarja → 1. kierros"
    assert clean_text("Sauna &amp; kahvi") == "Sauna & kahvi"
    assert clean_text(None) == ""
    assert clean_text(12) == "12"
