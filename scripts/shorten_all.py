#!/usr/bin/env python3
import argparse
import hashlib
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.connection import get_connection
from crawler.url_shortener import shorten


def ensure_short_column():
    with get_connection() as conn:
        try:
            conn.execute("ALTER TABLE download_links ADD COLUMN short_url TEXT")
        except sqlite3.OperationalError:
            pass
        conn.commit()


def get_links(limit):
    with get_connection() as conn:
        q = """
            SELECT dl.id, dl.driveseed_url, dl.quality, dl.episode, dl.season,
                   m.title AS movie_title
            FROM download_links dl
            JOIN movies m ON m.id = dl.movie_id
            WHERE dl.short_url IS NULL OR TRIM(dl.short_url) = ''
            ORDER BY dl.id
        """
        if limit:
            q += " LIMIT ?"
            rows = conn.execute(q, (limit,)).fetchall()
        else:
            rows = conn.execute(q).fetchall()
    return [dict(r) for r in rows]


def update_short(driveseed, short_url):
    with get_connection() as conn:
        conn.execute(
            "UPDATE download_links SET short_url = ? WHERE driveseed_url = ?",
            (short_url, driveseed),
        )
        conn.commit()


def make_alias(prefix, title, driveseed):
    h = hashlib.sha1(driveseed.encode("utf-8")).hexdigest()[:6]
    base = re.sub(r"[^A-Za-z0-9]", "", title or "link")[:18].lower()
    return prefix + (base or "x") + h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="auto", choices=["auto", "shrtfly", "shrinkearn"])
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--alias-prefix", default=None)
    ap.add_argument("--ad-type", type=int, choices=[1, 2], default=None)
    args = ap.parse_args()

    ensure_short_column()
    links = get_links(args.limit)
    if not links:
        print("No links need shortening.")
        return 0

    ok = 0
    fail = 0
    total = len(links)
    for i, link in enumerate(links, 1):
        url = link["driveseed_url"]
        alias = make_alias(args.alias_prefix, link.get("movie_title"), url) if args.alias_prefix else None
        res = shorten(url, provider=args.provider, alias=alias, ad_type=args.ad_type)
        if res.ok and res.short_url:
            update_short(url, res.short_url)
            ok += 1
            print("[%d/%d] OK %s -> %s" % (i, total, url[:70], res.short_url))
        else:
            fail += 1
            print("[%d/%d] FAIL %s: %s" % (i, total, url[:70], res.error))

    print("Shortened %d/%d; failed=%d" % (ok, total, fail))
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
