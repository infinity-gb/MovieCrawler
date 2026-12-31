from crawler.url_discovery import normalize_url, is_valid_url, dedupe


def test_normalize_url_strips_tracking_params():
    url = "https://example.com/page?utm_source=foo&utm_medium=bar&id=42#frag"
    assert normalize_url(url) == "https://example.com/page?id=42"


def test_normalize_url_strips_www():
    assert normalize_url("https://www.example.com/a") == "https://example.com/a"


def test_normalize_url_strips_trailing_slash():
    assert normalize_url("https://example.com/a/") == "https://example.com/a"


def test_is_valid_url_rejects_assets():
    assert not is_valid_url("https://example.com/image.jpg")
    assert not is_valid_url("https://example.com/style.css")
    assert not is_valid_url("https://example.com/script.js")


def test_is_valid_url_rejects_ignored_domains():
    assert not is_valid_url("https://facebook.com/page")
    assert not is_valid_url("https://google-analytics.com/x")
    assert not is_valid_url("https://doubleclick.net/px")


def test_is_valid_url_accepts_normal():
    assert is_valid_url("https://moviesmod.ceo/download-movie")
    assert is_valid_url("https://driveseed.org/file/abc123")


def test_is_valid_url_rejects_bad_scheme():
    assert not is_valid_url("ftp://example.com/a")
    assert not is_valid_url("javascript:alert(1)")


def test_dedupe_preserves_order():
    items = ["a", "b", "a", "c", "b"]
    assert dedupe(items) == ["a", "b", "c"]
