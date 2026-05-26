#!/usr/bin/env python3
"""
Build a structured knowledge base from extracted YouTube captions.

Reads captions.json, calls Claude per transcript to extract structured
training knowledge, and stores results in kb.sqlite.

Usage:
    python build_kb.py
    python build_kb.py --input captions.json --db kb.sqlite
    python build_kb.py --model claude-haiku-4-5  # ~5x cheaper, less thorough
    python build_kb.py --delay 0.5               # faster (mind rate limits)
"""

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    import anthropic
except ImportError:
    sys.exit("Missing dependency: pip install anthropic")

SYSTEM_PROMPT = """\
You are a knowledge extraction assistant specialising in bodyweight strength training.
Your task is to analyse YouTube video transcripts from the channel @Kboges (Kyle Boggeman),
a bodyweight strength coach known for:
- Minimalist, high-frequency training (pull/push/legs, often daily)
- Mastery of fundamental movements: pull-ups, dips, push-ups, rows, pistol squats
- Emphasis on straight-arm strength (front lever, planche progressions)
- Skill over volume: quality reps, full range of motion, slow controlled eccentrics
- Simple programming: greasing the groove, daily practice, sub-maximal effort
- Mindset: consistency, patience, long-term thinking over quick fixes

Extract structured knowledge faithfully from the transcript. Only include information
actually present in the transcript — do not invent or infer beyond what is stated.
If a field is not covered in the video, use null for optional fields or an empty array.
Return ONLY valid JSON matching the schema provided. No preamble, no explanation."""

KB_SCHEMA = {
    "type": "object",
    "properties": {
        "topic": {
            "type": "string",
            "description": "Primary topic (e.g. pull training, push training, leg training, programming, mindset, nutrition, mobility, skill work)"
        },
        "summary": {
            "type": "string",
            "description": "2-3 sentence summary of the video's main point"
        },
        "key_principles": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Actionable principles or insights stated in the video"
        },
        "exercises": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "cues": {"type": "array", "items": {"type": "string"}}
                },
                "required": ["name", "cues"],
                "additionalProperties": False
            },
            "description": "Exercises mentioned with form cues or coaching points"
        },
        "programming": {
            "type": "object",
            "properties": {
                "sets": {"type": ["string", "null"]},
                "reps": {"type": ["string", "null"]},
                "frequency": {"type": ["string", "null"]},
                "other": {"type": ["string", "null"]}
            },
            "required": ["sets", "reps", "frequency", "other"],
            "additionalProperties": False,
            "description": "Specific programming details mentioned (sets, reps, frequency)"
        },
        "notable_quotes": {
            "type": "array",
            "items": {"type": "string"},
            "description": "1-3 direct quotes worth preserving verbatim"
        },
        "tags": {
            "type": "array",
            "items": {"type": "string"},
            "description": "2-5 keyword tags for retrieval (e.g. pull-ups, front-lever, frequency, mindset)"
        }
    },
    "required": ["topic", "summary", "key_principles", "exercises", "programming", "notable_quotes", "tags"],
    "additionalProperties": False
}


def init_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS videos (
            id             TEXT PRIMARY KEY,
            title          TEXT,
            url            TEXT,
            upload_date    TEXT,
            caption_type   TEXT,
            topic          TEXT,
            summary        TEXT,
            key_principles TEXT,
            exercises      TEXT,
            programming    TEXT,
            notable_quotes TEXT,
            tags           TEXT,
            transcript     TEXT,
            source         TEXT DEFAULT 'youtube',
            processed_at   TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS skipped (
            id          TEXT PRIMARY KEY,
            title       TEXT,
            url         TEXT,
            reason      TEXT
        )
    """)
    # Safe migrations for existing DBs
    for col, default in [("transcript", "''"), ("source", "'youtube'")]:
        try:
            conn.execute(f"ALTER TABLE videos ADD COLUMN {col} TEXT DEFAULT {default}")
        except sqlite3.OperationalError:
            pass
    conn.commit()
    return conn


def get_done_ids(conn: sqlite3.Connection) -> set[str]:
    ids = set()
    for row in conn.execute("SELECT id FROM videos"):
        ids.add(row[0])
    for row in conn.execute("SELECT id FROM skipped"):
        ids.add(row[0])
    return ids


def insert_video(conn: sqlite3.Connection, video: dict, kb: dict) -> None:
    conn.execute("""
        INSERT OR REPLACE INTO videos
            (id, title, url, upload_date, caption_type, topic, summary,
             key_principles, exercises, programming, notable_quotes, tags,
             transcript, source, processed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        video["id"],
        video["title"],
        video["url"],
        video.get("upload_date", ""),
        video.get("caption_type", ""),
        kb["topic"],
        kb["summary"],
        json.dumps(kb["key_principles"]),
        json.dumps(kb["exercises"]),
        json.dumps(kb["programming"]),
        json.dumps(kb["notable_quotes"]),
        json.dumps(kb["tags"]),
        video.get("transcript", ""),
        "youtube",
        datetime.now(timezone.utc).isoformat(),
    ))
    conn.commit()


def insert_skipped(conn: sqlite3.Connection, video: dict, reason: str) -> None:
    conn.execute("""
        INSERT OR REPLACE INTO skipped (id, title, url, reason)
        VALUES (?, ?, ?, ?)
    """, (video["id"], video["title"], video.get("url", ""), reason))
    conn.commit()


def extract_kb(client: anthropic.Anthropic, model: str, video: dict) -> dict | None:
    transcript = video["transcript"]

    # Truncate very long transcripts to avoid token limits (~60k chars ≈ ~15k tokens)
    if len(transcript) > 60_000:
        transcript = transcript[:60_000] + "\n[transcript truncated]"

    user_message = (
        f"Video title: {video['title']}\n\n"
        f"Transcript:\n{transcript}"
    )

    with client.messages.stream(
        model=model,
        max_tokens=2048,
        system=[{
            "type": "text",
            "text": SYSTEM_PROMPT,
            "cache_control": {"type": "ephemeral"},
        }],
        messages=[{"role": "user", "content": user_message}],
        output_config={
            "format": {
                "type": "json_schema",
                "schema": KB_SCHEMA,
            }
        },
    ) as stream:
        for _ in stream.text_stream:
            pass  # consume stream; we want get_final_message() only
        msg = stream.get_final_message()

    text = next((b.text for b in msg.content if b.type == "text"), None)
    if not text:
        return None

    return json.loads(text)


def estimate_cost(n_videos: int, model: str) -> str:
    # Rough estimate: ~2500 input tokens/video, ~600 output tokens/video
    # System prompt (~400 tokens) cached after first call
    if "opus" in model:
        input_rate, output_rate = 5.0, 25.0
    elif "sonnet" in model:
        input_rate, output_rate = 3.0, 15.0
    else:  # haiku
        input_rate, output_rate = 1.0, 5.0

    input_cost = (n_videos * 2500 / 1_000_000) * input_rate
    output_cost = (n_videos * 600 / 1_000_000) * output_rate
    return f"~${input_cost + output_cost:.2f} (rough estimate)"


def main():
    parser = argparse.ArgumentParser(description="Build SQLite KB from captions.json using Claude.")
    parser.add_argument("--input", default="captions.json", help="Input captions file (default: captions.json)")
    parser.add_argument("--db", default="kb.sqlite", help="Output SQLite database (default: kb.sqlite)")
    parser.add_argument("--model", default="claude-opus-4-7",
                        help="Claude model (default: claude-opus-4-7; try claude-haiku-4-5 for ~5x cheaper)")
    parser.add_argument("--delay", type=float, default=1.0, help="Seconds between API calls (default: 1.0)")
    args = parser.parse_args()

    input_path = Path(args.input)
    db_path = Path(args.db)

    if not input_path.exists():
        sys.exit(f"Input file not found: {input_path}")

    captions = json.loads(input_path.read_text(encoding="utf-8"))
    videos = captions.get("videos", [])

    if not videos:
        sys.exit("No videos found in captions file.")

    conn = init_db(db_path)
    done_ids = get_done_ids(conn)
    remaining = [v for v in videos if v["id"] not in done_ids]

    print(f"Model:     {args.model}")
    print(f"Videos:    {len(videos)} total, {len(done_ids)} done, {len(remaining)} remaining")
    print(f"Cost est:  {estimate_cost(len(remaining), args.model)}")
    print(f"Output:    {db_path.resolve()}")
    print()

    if not remaining:
        print("All videos already processed.")
        conn.close()
        return

    client = anthropic.Anthropic()
    ok = 0
    skipped = 0

    for i, video in enumerate(remaining, 1):
        title = video["title"]
        print(f"[{i}/{len(remaining)}] {title}")

        try:
            kb = extract_kb(client, args.model, video)
            if kb:
                insert_video(conn, video, kb)
                print(f"  OK — {kb['topic']} | {', '.join(kb['tags'][:3])}")
                ok += 1
            else:
                insert_skipped(conn, video, "empty_response")
                print("  SKIPPED — empty response")
                skipped += 1
        except anthropic.RateLimitError as e:
            wait = int(getattr(e.response, "headers", {}).get("retry-after", "60"))
            print(f"  Rate limited — waiting {wait}s...")
            time.sleep(wait)
            # Retry once
            try:
                kb = extract_kb(client, args.model, video)
                if kb:
                    insert_video(conn, video, kb)
                    print(f"  OK (retry) — {kb['topic']}")
                    ok += 1
                else:
                    insert_skipped(conn, video, "empty_response_after_retry")
                    skipped += 1
            except Exception as e2:
                insert_skipped(conn, video, f"error: {e2}")
                print(f"  SKIPPED — {e2}")
                skipped += 1
        except Exception as e:
            insert_skipped(conn, video, f"error: {e}")
            print(f"  SKIPPED — {e}")
            skipped += 1

        if i < len(remaining):
            time.sleep(args.delay)

    conn.close()
    print(f"\n{'='*50}")
    print(f"Done. {ok} extracted, {skipped} skipped.")
    print(f"Database: {db_path.resolve()}")
    print()
    print("Query examples:")
    print(f"  sqlite3 {db_path} \"SELECT title, topic FROM videos LIMIT 10;\"")
    print(f"  sqlite3 {db_path} \"SELECT title FROM videos WHERE tags LIKE '%pull-ups%';\"")


if __name__ == "__main__":
    main()
