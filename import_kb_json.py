#!/usr/bin/env python3
"""
Import KB entries from Claude's JSON output into kb.sqlite.

Usage:
    python import_kb_json.py output.json
    python import_kb_json.py output.json --db kb.sqlite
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
    for col, default in [("transcript", "''"), ("source", "'youtube'")]:
        try:
            conn.execute(f"ALTER TABLE videos ADD COLUMN {col} TEXT DEFAULT {default}")
        except sqlite3.OperationalError:
            pass
    conn.commit()
    return conn


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", help="JSON file with Claude's output (array of KB entries)")
    parser.add_argument("--db", default="kb.sqlite")
    args = parser.parse_args()

    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = [data]  # single entry

    conn = init_db(Path(args.db))
    now = datetime.now(timezone.utc).isoformat()
    ok = skipped = 0

    for entry in data:
        try:
            conn.execute("""
                INSERT OR REPLACE INTO videos
                    (id, title, url, upload_date, caption_type, topic, summary,
                     key_principles, exercises, programming, notable_quotes, tags,
                     transcript, source, processed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                entry["id"], entry["title"], entry.get("url",""),
                entry.get("upload_date",""), entry.get("caption_type",""),
                entry["topic"], entry["summary"],
                json.dumps(entry["key_principles"]),
                json.dumps(entry["exercises"]),
                json.dumps(entry["programming"]),
                json.dumps(entry["notable_quotes"]),
                json.dumps(entry["tags"]),
                entry.get("transcript",""),
                entry.get("source", "youtube"),
                now,
            ))
            print(f"  OK — {entry['title'][:60]}")
            ok += 1
        except Exception as e:
            print(f"  FAILED — {entry.get('title','?')}: {e}")
            skipped += 1

    conn.commit()
    conn.close()
    print(f"\n{ok} inserted, {skipped} failed → {Path(args.db).resolve()}")


if __name__ == "__main__":
    main()
