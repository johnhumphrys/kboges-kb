#!/usr/bin/env python3
"""
Show what's in the Kboges KB — acts as a processing log.

Usage:
    python status.py
    python status.py --db kb.sqlite
"""

import argparse
import json
import sqlite3
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="kb.sqlite")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"Database not found: {db_path}")
        return

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # ── Totals ──────────────────────────────────────────────────
    total = conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    youtube = conn.execute("SELECT COUNT(*) FROM videos WHERE source='youtube' OR source IS NULL").fetchone()[0]
    docs = conn.execute("SELECT COUNT(*) FROM videos WHERE source='document'").fetchone()[0]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    skipped = conn.execute("SELECT COUNT(*) FROM skipped").fetchone()[0] if "skipped" in tables else 0

    print("=" * 55)
    print("  Kboges Knowledge Base — Status")
    print("=" * 55)
    print(f"  Total entries : {total}")
    print(f"  YouTube videos: {youtube}")
    print(f"  Documents     : {docs}")
    print(f"  Skipped       : {skipped}")
    print()

    # ── Topics ──────────────────────────────────────────────────
    topics = conn.execute("""
        SELECT topic, COUNT(*) as n
        FROM videos
        GROUP BY topic
        ORDER BY n DESC
    """).fetchall()

    print("  By topic:")
    for t in topics:
        bar = "#" * min(t["n"], 30)
        print(f"    {t['topic'] or 'unknown':<22} {bar} {t['n']}")
    print()

    # ── Sources ─────────────────────────────────────────────────
    sources = conn.execute("""
        SELECT COALESCE(source, 'youtube') as src, COUNT(*) as n
        FROM videos
        GROUP BY src
        ORDER BY n DESC
    """).fetchall()

    if len(sources) > 1:
        print("  By source:")
        for s in sources:
            print(f"    {s['src']:<20} {s['n']}")
        print()

    # ── Top tags ────────────────────────────────────────────────
    all_tags: dict[str, int] = {}
    for row in conn.execute("SELECT tags FROM videos WHERE tags IS NOT NULL"):
        for tag in json.loads(row["tags"] or "[]"):
            all_tags[tag] = all_tags.get(tag, 0) + 1

    top_tags = sorted(all_tags.items(), key=lambda x: -x[1])[:15]
    print("  Top tags:")
    for tag, count in top_tags:
        print(f"    {tag:<28} {count}")
    print()

    # ── Recently added ──────────────────────────────────────────
    recent = conn.execute("""
        SELECT title, source, processed_at
        FROM videos
        WHERE processed_at IS NOT NULL
        ORDER BY processed_at DESC
        LIMIT 10
    """).fetchall()

    if recent:
        print("  Recently added:")
        for r in recent:
            src = r["source"] or "youtube"
            ts = (r["processed_at"] or "")[:10]
            print(f"    [{ts}] {r['title'][:45]:<45} ({src})")
        print()

    # ── Skipped entries ─────────────────────────────────────────
    if skipped and "skipped" in tables:
        skip_rows = conn.execute("""
            SELECT title, reason FROM skipped ORDER BY reason
        """).fetchall()
        print("  Skipped entries:")
        for s in skip_rows:
            print(f"    {s['reason']:<30} {s['title'][:40]}")
        print()

    # ── DB size ─────────────────────────────────────────────────
    size_mb = db_path.stat().st_size / 1_048_576
    print(f"  DB size: {size_mb:.1f} MB  ({db_path.resolve()})")
    print("=" * 55)

    conn.close()


if __name__ == "__main__":
    main()
