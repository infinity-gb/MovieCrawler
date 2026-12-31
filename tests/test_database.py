from database.manager import (
    add_task,
    get_tasks,
    mark_task_running,
    mark_task_completed,
    mark_task_failed,
    retry_failed_tasks,
    reset_running_tasks,
    upsert_movie,
    movie_exists,
    insert_download_link,
    get_movie_with_links,
    get_quality_count,
    get_status_summary,
    get_stored_seasons,
    get_episode_counts_by_season,
)


def test_add_task_and_get(temp_db):
    tid = add_task("https://example.com/movie")
    tasks = get_tasks()
    assert len(tasks) == 1
    assert tasks[0]["id"] == tid
    assert tasks[0]["status"] == "PENDING"


def test_task_lifecycle(temp_db):
    tid = add_task("https://example.com/movie")
    mark_task_running(tid)
    running = get_tasks("RUNNING")
    assert len(running) == 1 and running[0]["attempts"] == 1
    mark_task_completed(tid)
    assert len(get_tasks("COMPLETED")) == 1


def test_task_failed_and_retry(temp_db):
    tid = add_task("https://example.com/x")
    mark_task_failed(tid, "boom")
    failed = get_tasks("FAILED")
    assert len(failed) == 1 and failed[0]["last_error"] == "boom"
    assert retry_failed_tasks() == 1
    assert get_tasks("PENDING")[0]["id"] == tid


def test_reset_running_tasks(temp_db):
    tid = add_task("https://example.com/x")
    mark_task_running(tid)
    assert reset_running_tasks() == 1
    assert get_tasks("PENDING")[0]["id"] == tid


def test_movie_and_links(temp_db):
    mid = upsert_movie("https://site/movie1", "Movie One", is_series=False)
    assert movie_exists("https://site/movie1")
    insert_download_link(mid, "https://driveseed.org/file/aaa", "1080p", "Hindi", "f1.mkv", "1GB")
    insert_download_link(mid, "https://driveseed.org/file/bbb", "720p", "Hindi", "f2.mkv", "500MB")
    assert get_quality_count(mid) == 2
    state = get_movie_with_links("https://site/movie1")
    assert state["movie"]["title"] == "Movie One"
    assert len(state["links"]) == 2


def test_series_dedup(temp_db):
    mid = upsert_movie("https://site/series1", "Show", is_series=True, total_seasons=3)
    insert_download_link(mid, "https://driveseed.org/file/aaa", "1080p", None, None, None, episode="S01E01", season=1)
    insert_download_link(mid, "https://driveseed.org/file/aaa", "1080p", None, None, None, episode="S01E01", season=1)
    state = get_movie_with_links("https://site/series1")
    assert len(state["links"]) == 1
    assert get_stored_seasons(mid) == [1]
    assert get_episode_counts_by_season(mid) == {1: 1}


def test_status_summary(temp_db):
    add_task("https://example.com/a")
    add_task("https://example.com/b")
    summary = get_status_summary()
    assert summary["total_tasks"] == 2
    assert summary["tasks"]["PENDING"] == 2
    assert summary["total_movies"] == 0
