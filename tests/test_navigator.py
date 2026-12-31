from crawler.navigator import (
    _strip_www,
    _same_site,
    _base_url,
    _is_chain_url,
    _is_ad_url,
    _is_driveseed_target,
    _is_blank_or_loading,
    _parse_season_filter,
)
from crawler import coordinator as coord


def test_strip_www():
    assert _strip_www("www.example.com") == "example.com"
    assert _strip_www("WWW.Example.COM") == "example.com"
    assert _strip_www("example.com") == "example.com"


def test_same_site():
    assert _same_site("www.example.com", "example.com") is True
    assert _same_site("moviesmod.ceo", "modlist.in") is False


def test_base_url():
    assert _base_url("https://example.com/a?b=1#c") == "https://example.com/a"
    assert _base_url("https://example.com/") == "https://example.com/"


def test_is_chain_url():
    assert _is_chain_url("https://thenaukriadda.in/?sid=x") is True
    assert _is_chain_url("https://driveseed.org/file/abc") is True
    assert _is_chain_url("https://modpro.blog/archives/1") is True
    assert _is_chain_url("https://example.com/x") is False
    assert _is_chain_url("") is False


def test_is_ad_url():
    assert _is_ad_url("https://opera.com/gx") is True
    assert _is_ad_url("https://googlesyndication.com/") is True
    assert _is_ad_url("https://example.com/x") is False
    assert _is_ad_url("") is False


def test_is_driveseed_target():
    assert _is_driveseed_target("https://driveseed.org/file/abc") is True
    assert _is_driveseed_target("https://driveseed.org/list/xyz") is True
    assert _is_driveseed_target("https://driveseed.org/other") is False
    assert _is_driveseed_target("") is False


def test_is_blank_or_loading():
    assert _is_blank_or_loading("about:blank") is True
    assert _is_blank_or_loading("chrome://newtab") is True
    assert _is_blank_or_loading("data:text/html,hi") is True
    assert _is_blank_or_loading("edge://settings") is True
    assert _is_blank_or_loading("https://example.com") is False
    assert _is_blank_or_loading("") is True


def test_parse_season_filter(monkeypatch):
    monkeypatch.delenv("SEASON_FILTER", raising=False)
    assert _parse_season_filter() == set()
    monkeypatch.setenv("SEASON_FILTER", "3")
    assert _parse_season_filter() == {3}
    monkeypatch.setenv("SEASON_FILTER", "1, 3, x")
    assert _parse_season_filter() == {1, 3}


def test_should_skip_processed(monkeypatch):
    monkeypatch.delenv("SKIP_PROCESSED", raising=False)
    assert coord._should_skip_processed("https://x") is False
    monkeypatch.setenv("SKIP_PROCESSED", "1")
    monkeypatch.setattr(coord, "movie_exists", lambda url: True)
    assert coord._should_skip_processed("https://x") is True
    monkeypatch.setattr(coord, "movie_exists", lambda url: False)
    assert coord._should_skip_processed("https://x") is False
