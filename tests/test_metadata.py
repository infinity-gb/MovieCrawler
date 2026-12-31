from crawler.metadata_extractor import (
    parse_quality_language,
    parse_series_info,
    extract_season_from_episode,
)


def test_parse_quality_language_basic():
    q, l = parse_quality_language("Movie.2026.1080p.Hindi.English.mkv")
    assert q == "1080p"
    assert l and "Hindi" in l and "English" in l


def test_parse_quality_language_empty():
    q, l = parse_quality_language("")
    assert q is None and l is None


def test_parse_series_info_range():
    is_series, total, label = parse_series_info(
        "Download Emily in Paris (Season 1-6) Dual Audio"
    )
    assert is_series is True
    assert total == 6
    assert label == "Season 1-6"


def test_parse_series_info_single():
    is_series, total, label = parse_series_info("Some Show Season 3")
    assert is_series is True
    assert total == 3
    assert label == "Season 3"


def test_parse_series_info_movie():
    is_series, total, label = parse_series_info("Just a Movie (2026)")
    assert is_series is False
    assert total is None


def test_extract_season_from_episode():
    assert extract_season_from_episode("S03E05", None) == 3
    assert extract_season_from_episode(None, "Show.S02E01.mkv") == 2
    assert extract_season_from_episode("Episode 4", None) is None
