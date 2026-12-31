#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PY="$SCRIPT_DIR/venv/bin/python"
PIP="$SCRIPT_DIR/venv/bin/pip"

log()  { echo "[run.sh] $*"; }
warn() { echo "[run.sh] WARN: $*" >&2; }

ensure_venv() {
    if [ ! -x "$PY" ]; then
        echo "venv not found at $PY" >&2
        echo "Run: python -m venv venv && ./run.sh setup" >&2
        exit 1
    fi
}

cmd_setup() {
    ensure_venv
    log "Installing Python dependencies..."
    "$PIP" install -q -r requirements.txt
    log "Installing Playwright Chromium..."
    "$PY" -m playwright install chromium
    log "Initializing database..."
    "$PY" main.py init
    log "Setup complete."
}

cmd_crawl() {
    ensure_venv
    "$PY" main.py crawl "$@"
}

cmd_shorten() {
    ensure_venv
    "$PY" main.py shorten "$@"
}

cmd_shorten_all() {
    ensure_venv
    local provider="${SHORT_PROVIDER:-auto}"
    local limit="${SHORT_LIMIT:-20}"
    local prefix="${ALIAS_PREFIX:-mc}"
    local args=(--provider "$provider" --limit "$limit" --alias-prefix "$prefix")
    if [ -n "${AD_TYPE:-}" ]; then
        args+=(--ad-type "$AD_TYPE")
    fi
    "$PY" scripts/shorten_all.py "${args[@]}" "$@"
}

cmd_export() {
    ensure_venv
    if [ "$#" -gt 0 ]; then
        "$PY" scripts/export_with_short.py "$@"
    else
        "$PY" scripts/export_with_short.py --output "${OUTPUT:-data/export.json}"
    fi
}

cmd_status() {
    ensure_venv
    "$PY" main.py status
}

cmd_tasks() {
    ensure_venv
    "$PY" main.py tasks "$@"
}

cmd_retry() {
    ensure_venv
    "$PY" main.py retry
}

cmd_pipeline() {
    ensure_venv
    local limit="${LIMIT:-1}"
    local short_limit="${SHORT_LIMIT:-20}"
    local output="${OUTPUT:-data/export.json}"
    local category="${CATEGORY:-}"

    log "Step 1/3: crawl (limit=$limit)"
    if [ -n "$category" ]; then
        "$PY" main.py crawl --limit "$limit" --category "$category" || warn "crawl exited non-zero"
    else
        "$PY" main.py crawl --limit "$limit" || warn "crawl exited non-zero"
    fi

    log "Step 2/3: shorten-all (limit=$short_limit)"
    SHORT_PROVIDER="${SHORT_PROVIDER:-auto}" SHORT_LIMIT="$short_limit" ALIAS_PREFIX="${ALIAS_PREFIX:-mc}" cmd_shorten_all || warn "shorten-all exited non-zero"

    log "Step 3/3: export -> $output"
    "$PY" scripts/export_with_short.py --output "$output"

    log "Pipeline complete."
    "$PY" main.py status
}

cmd_delete() {
    ensure_venv
    "$PY" scripts/delete_data.py "$@"
}

cmd_help() {
    cat <<HELP
MovieCrawler service manager

Usage: ./run.sh <command> [args...]

Commands:
  setup          Install deps + Chromium, init DB
  crawl [args]   Crawl pending tasks (passes to main.py crawl)
  shorten <url>  Shorten one URL (main.py shorten)
  shorten-all    Batch shorten stored driveseed URLs and save short_url
  export         Export JSON including short_url (default data/export.json)
  status         Show tasks/movies/links summary
  tasks [args]   List crawl tasks
  retry          Reset FAILED tasks to PENDING
  pipeline       crawl -> shorten-all -> export -> status
  delete [args]  Delete bad movie/link data (see scripts/delete_data.py --help)
  help           Show this help

Environment variables:
  LIMIT            Crawl limit for pipeline (default 1)
  CATEGORY         bollywood | hollywood
  SHORT_LIMIT      Max links to shorten (default 20)
  SHORT_PROVIDER   auto | shrtfly | shrinkearn
  ALIAS_PREFIX     Prefix for auto aliases (default mc)
  AD_TYPE          1 mainstream, 2 adult (ShrtFly)
  OUTPUT           JSON export path (default data/export.json)
  HEADLESS         true/false (from .env)
  SEASON_FILTER    e.g. 3 or 1,3

Examples:
  ./run.sh setup
  HEADLESS=false ./run.sh crawl --limit 1 --category hollywood
  ./run.sh shorten "https://driveseed.org/file/abc" --provider shrtfly
  ./run.sh shorten-all --limit 10
  ./run.sh export
  LIMIT=2 SHORT_LIMIT=30 ./run.sh pipeline
HELP
}

case "${1:-help}" in
    setup)        shift || true; cmd_setup "$@" ;;
    crawl)        shift; cmd_crawl "$@" ;;
    shorten)      shift || true; cmd_shorten "$@" ;;
    shorten-all)  shift || true; cmd_shorten_all "$@" ;;
    export)       shift || true; cmd_export "$@" ;;
    status)       shift || true; cmd_status "$@" ;;
    tasks)        shift || true; cmd_tasks "$@" ;;
    retry)        shift || true; cmd_retry "$@" ;;
    pipeline)     shift || true; cmd_pipeline "$@" ;;
    delete)       shift || true; cmd_delete "$@" ;;
    help|-h|--help) cmd_help ;;
    *) echo "Unknown command: $1" >&2; cmd_help; exit 1 ;;
esac
