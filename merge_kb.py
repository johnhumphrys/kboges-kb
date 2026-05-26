#!/usr/bin/env python3
"""
Merge all enr_XX.json enrichment files with captions.json and import into kb.sqlite.

Run this after all enrichment batches are complete.

Usage:
    python merge_kb.py
    python merge_kb.py --enr-dir kb_work/enr --input captions.json --db kb.sqlite
"""

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def init_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS videos (
            id TEXT PRIMARY KEY, title TEXT, url TEXT, upload_date TEXT,
            caption_type TEXT, topic TEXT, summary TEXT,
            key_principles TEXT, exercises TEXT, programming TEXT,
            notable_quotes TEXT, tags TEXT, transcript TEXT,
            source TEXT DEFAULT 'youtube', processed_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS skipped (
            id TEXT PRIMARY KEY, title TEXT, url TEXT, reason TEXT
        )
    """)
    for col, default in [("transcript", "''"), ("source", "'youtube'")]:
        try:
            conn.execute(f"ALTER TABLE videos ADD COLUMN {col} TEXT DEFAULT {default}")
        except sqlite3.OperationalError:
            pass
    conn.commit()
    return conn


def load_enrichments(enr_dir: Path) -> dict:
    """Load all enr_XX.json files into a single {video_id: fields} dict."""
    combined = {}
    for f in sorted(enr_dir.glob("enr_*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        combined.update(data)
        print(f"  Loaded {f.name}: {len(data)} entries")
    return combined


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--enr-dir", default="kb_work/enr")
    parser.add_argument("--input", default="captions.json")
    parser.add_argument("--db", default="kb.sqlite")
    args = parser.parse_args()

    enr_dir = Path(args.enr_dir)
    input_path = Path(args.input)
    db_path = Path(args.db)

    print("Loading enrichment files...")
    enrichments = load_enrichments(enr_dir)
    print(f"  Total enriched: {len(enrichments)} videos\n")

    captions = json.loads(input_path.read_text(encoding="utf-8"))
    videos = captions.get("videos", [])
    print(f"Loading {len(videos)} videos from {input_path.name}...")

    conn = init_db(db_path)
    now = datetime.now(timezone.utc).isoformat()

    ok = skipped = missing = 0

    for video in videos:
        vid_id = video["id"]
        enr = enrichments.get(vid_id)

        if not enr:
            conn.execute(
                "INSERT OR IGNORE INTO skipped (id, title, url, reason) VALUES (?,?,?,?)",
                (vid_id, video["title"], video.get("url",""), "no_enrichment")
            )
            print(f"  MISSING enrichment — {video['title'][:60]}")
            missing += 1
            continue

        try:
            conn.execute("""
                INSERT OR REPLACE INTO videos
                    (id, title, url, upload_date, caption_type, topic, summary,
                     key_principles, exercises, programming, notable_quotes, tags,
                     transcript, source, processed_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                vid_id,
                video["title"],
                video.get("url", ""),
                video.get("upload_date", ""),
                video.get("caption_type", ""),
                enr["topic"],
                enr["summary"],
                json.dumps(enr["key_principles"]),
                json.dumps(enr["exercises"]),
                json.dumps(enr["programming"]),
                json.dumps(enr["notable_quotes"]),
                json.dumps(enr["tags"]),
                video.get("transcript", ""),
                "youtube",
                now,
            ))
            ok += 1
        except Exception as e:
            print(f"  ERROR — {video['title'][:50]}: {e}")
            skipped += 1

    conn.commit()
    conn.close()

    print(f"\n{'='*50}")
    print(f"Imported: {ok}  |  Missing enrichment: {missing}  |  Errors: {skipped}")
    print(f"Database: {db_path.resolve()}")

    if missing:
        print(f"\nNote: {missing} videos had no enrichment file.")
        print("Re-run the enrichment for those batches and run merge_kb.py again.")


if __name__ == "__main__":
    main()
