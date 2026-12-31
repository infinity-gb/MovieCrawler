import json
from crawler.exporter import export_to_json
from database.manager import upsert_movie, insert_download_link


def test_export_to_json(temp_db, tmp_path):
    mid = upsert_movie("https://site/m1", "Test Movie", is_series=False)
    insert_download_link(mid, "https://driveseed.org/file/x", "1080p", "Hindi", "test.mkv", "1GB")
    out = tmp_path / "out.json"
    result = export_to_json(out)
    assert result == out
    data = json.loads(out.read_text())
    assert data["total_movies"] == 1
    assert data["total_links"] == 1
    assert data["movies"][0]["title"] == "Test Movie"
    assert data["movies"][0]["links"][0]["quality"] == "1080p"
