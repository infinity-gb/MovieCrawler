# MovieCrawler

A modular, manually built movie/series crawler using Python, Playwright, and SQLite.

## What it does

- Discovers target sites via `modlist.in` (bollywood / hollywood tabs, alternating per session)
- Extracts movie/series pages, quality links, and season/episode structure
- Follows the intermediate chain (`Fast Server` -> `thenaukriadda` -> `Generate link` -> `Go to download` -> `driveseed.org`)
- Resolves `driveseed.org/file/...` and `driveseed.org/list/...` (batch -> per-episode metadata)
- Stores movies, seasons, episodes, qualities, sizes, languages, and driveseed URLs in SQLite
- Manages persistent crawl tasks (PENDING/RUNNING/COMPLETED/FAILED) with retry/resume
- Exports all data as structured JSON

## Project layout

    MovieCrawler/
    |-- config/         settings + sqlite connection
    |-- crawler/        browser manager, discovery, navigator, metadata, human behavior, coordinator, exporter, shortener
    |-- database/       SQLite schema + task/movie/link CRUD
    |-- tests/          pytest suite (pure-logic, no browser)
    |-- data/           crawler.db (runtime), export.json, session state
    |-- logs/           crawler.log
    |-- main.py         CLI entry point
    |-- requirements.txt
    `-- .env.example

## Setup

    python -m venv venv
    source venv/bin/activate.fish   # fish shell (or activate on bash/zsh)
    pip install -r requirements.txt
    python -m playwright install chromium
    cp .env.example .env            # edit as needed

## CLI commands

    python main.py init                                 # initialize SQLite DB
    python main.py add-task <url> [--type auto|movie_page|archive|discover]
    python main.py tasks [--status PENDING|RUNNING|COMPLETED|FAILED]
    python main.py crawl [--limit N] [--category bollywood|hollywood] [--url URL] [--no-auto-discover]
    python main.py retry                                # reset FAILED -> PENDING
    python main.py status                               # summary of tasks/movies/links
    python main.py export [--output data/export.json]
    python main.py shorten <url> [--provider auto|shrinkearn|shrtfly]

## Useful environment variables

- `SEASON_FILTER=3` or `SEASON_FILTER=1,3` - restrict series crawling to specific seasons
- `MAX_QUALITY_LINKS=N` - limit quality links per page (testing only; do NOT set for full series)
- `SKIP_PROCESSED=1` - skip movies that already have complete links in DB
- `HEADLESS=false` - watch Chromium run
- `STEALTH=true` - inline JS patches for `navigator.webdriver`, plugins, languages, chrome.runtime
- `PROXY_URL` / `PROXIES_FILE` - rotate exit IPs per browser context

## Series workflow (default)

1. Series page -> parse season blocks (`Season N`, `S0N`, quality labels) -> keep only `Episode Links` (batch/zip links ignored)
2. `episodes.modpro.blog/archives/...` -> click `ALL EPISODES BATCH` only; skip individual `Episode 1..N` buttons
3. `driveseed.org/list/...` -> extract all `.list-group-item` episode links
4. Each `/file/...` -> parse `Name`, `Format`, `Size` -> normalize episode to `SxxExx`

## Testing

    python -m pytest

27 tests covering URL normalization/filtering, metadata parsing, SQLite task lifecycle, movie/series dedup, JSON export, and CLI parser.

## Notes

- `chat.md` is local documentation and is intentionally ignored by Git.
- Credentials (`.env`, `proxies.txt`) and runtime state (`data/*.db*`, `data/session_category.txt`) are ignored.
- Recovery: RUNNING tasks are reset to PENDING on next `crawl` start; browser restarts automatically when a page/context dies.
