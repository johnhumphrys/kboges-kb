#!/usr/bin/env python3
"""
Ingest PDF documents into the same KB SQLite database as build_kb.py.

Splits each PDF into chunks of ~3 pages, extracts structured knowledge
from each chunk via Claude, and stores results in kb.sqlite.

Usage:
    python ingest_docs.py training_guide.pdf
    python ingest_docs.py docs/                          # all PDFs in folder
    python ingest_docs.py *.pdf --model claude-haiku-4-5
    python ingest_docs.py doc.pdf --chunk-size 5         # 5 pages per chunk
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

try:
    from pypdf import PdfReader
except ImportError:
    sys.exit("Missing dependency: pip install pypdf")

SYSTEM_PROMPT = """\
You are a knowledge extraction assistant specialising in bodyweight strength training.
Your task is to analyse text from training documents by @Kboges (Kyle Boggeman),
a bodyweight strength coach known for:
- Minimalist, high-frequency training (pull/push/legs, often daily)
- Mastery of fundamental movements: pull-ups, dips, push-ups, rows, pistol squats
- Emphasis on straight-arm strength (front lever, planche progressions)
- Skill over volume: quality reps, full range of motion, slow controlled eccentrics
- Simple programming: greasing the groove, daily practice, sub-maximal effort
- Mindset: consistency, patience, long-term thinking over quick fixes

Extract structured knowledge faithfully from the text. Only include information
actually present in the text — do not invent or infer beyond what is stated.
If a field is not covered, use null for optional fields or an empty array.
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
            "description": "2-3 sentence summary of the content's main point"
        },
        "key_principles": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Actionable principles or insights stated in the text"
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
            "additionalProperties": False
        },
        "notable_quotes": {
            "type": "array",
            "items": {"type": "string"},
            "description": "1-3 direct quotes worth preserving verbatim"
        },
        "tags": {
            "type": "array",
            "items": {"type": "string"},
            "description": "2-5 keyword tags for retrieval"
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


def extract_pdf_pages(pdf_path: Path) -> list[str]:
    """Return a list of page text strings."""
    reader = PdfReader(str(pdf_path))
    pages = []
    for page in reader.pages:
        text = page.extract_text() or ""
        pages.append(text.strip())
    return pages


def chunk_pages(pages: list[str], chunk_size: int) -> list[tuple[int, int, str]]:
    """Group pages into chunks. Returns list of (start_page, end_page, text)."""
    chunks = []
    for start in range(0, len(pages), chunk_size):
        end = min(start + chunk_size, len(pages))
        text = "\n\n".join(pages[start:end]).strip()
        if text:
            chunks.append((start + 1, end, text))  # 1-indexed for display
    return chunks


def chunk_id(pdf_path: Path, start_page: int, end_page: int) -> str:
    stem = pdf_path.stem.replace(" ", "_")
    return f"doc:{stem}:p{start_page}-{end_page}"


def extract_kb(client: anthropic.Anthropic, model: str, title: str, text: str) -> dict | None:
    if len(text) > 60_000:
        text = text[:60_000] + "\n[text truncated]"

    user_message = f"Document section: {title}\n\nContent:\n{text}"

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
            pass
        msg = stream.get_final_message()

    text_out = next((b.text for b in msg.content if b.type == "text"), None)
    if not text_out:
        return None
    return json.loads(text_out)


def insert_chunk(conn: sqlite3.Connection, chunk_id: str, title: str,
                 pdf_path: Path, text: str, kb: dict) -> None:
    conn.execute("""
        INSERT OR REPLACE INTO videos
            (id, title, url, upload_date, caption_type, topic, summary,
             key_principles, exercises, programming, notable_quotes, tags,
             transcript, source, processed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        chunk_id,
        title,
        str(pdf_path.resolve()),
        "",
        "document",
        kb["topic"],
        kb["summary"],
        json.dumps(kb["key_principles"]),
        json.dumps(kb["exercises"]),
        json.dumps(kb["programming"]),
        json.dumps(kb["notable_quotes"]),
        json.dumps(kb["tags"]),
        text,
        "document",
        datetime.now(timezone.utc).isoformat(),
    ))
    conn.commit()


def insert_skipped_chunk(conn: sqlite3.Connection, chunk_id: str, title: str,
                         pdf_path: Path, reason: str) -> None:
    conn.execute("""
        INSERT OR REPLACE INTO skipped (id, title, url, reason)
        VALUES (?, ?, ?, ?)
    """, (chunk_id, title, str(pdf_path.resolve()), reason))
    conn.commit()


def collect_pdfs(paths: list[str]) -> list[Path]:
    pdfs = []
    for p in paths:
        path = Path(p)
        if path.is_dir():
            pdfs.extend(sorted(path.glob("*.pdf")))
        elif path.suffix.lower() == ".pdf" and path.exists():
            pdfs.append(path)
        else:
            print(f"Warning: skipping {p} (not a PDF or directory)")
    return pdfs


def main():
    parser = argparse.ArgumentParser(description="Ingest PDF documents into kb.sqlite.")
    parser.add_argument("paths", nargs="+", help="PDF files or directories to ingest")
    parser.add_argument("--db", default="kb.sqlite", help="SQLite database (default: kb.sqlite)")
    parser.add_argument("--model", default="claude-opus-4-7",
                        help="Claude model (default: claude-opus-4-7)")
    parser.add_argument("--chunk-size", type=int, default=3,
                        help="Pages per chunk (default: 3)")
    parser.add_argument("--delay", type=float, default=1.0,
                        help="Seconds between API calls (default: 1.0)")
    args = parser.parse_args()

    db_path = Path(args.db)
    pdfs = collect_pdfs(args.paths)

    if not pdfs:
        sys.exit("No PDF files found.")

    conn = init_db(db_path)
    done_ids = get_done_ids(conn)
    client = anthropic.Anthropic()

    total_ok = 0
    total_skipped = 0

    for pdf_path in pdfs:
        print(f"\nPDF: {pdf_path.name}")
        try:
            pages = extract_pdf_pages(pdf_path)
        except Exception as e:
            print(f"  Could not read PDF: {e}")
            continue

        chunks = chunk_pages(pages, args.chunk_size)
        print(f"  {len(pages)} pages → {len(chunks)} chunks (chunk size: {args.chunk_size})")

        for start_page, end_page, text in chunks:
            cid = chunk_id(pdf_path, start_page, end_page)
            title = f"{pdf_path.stem} (pages {start_page}–{end_page})"

            if cid in done_ids:
                print(f"  [{start_page}-{end_page}] ALREADY DONE")
                continue

            if not text:
                print(f"  [{start_page}-{end_page}] SKIPPED — blank pages")
                insert_skipped_chunk(conn, cid, title, pdf_path, "blank_pages")
                total_skipped += 1
                continue

            print(f"  [{start_page}-{end_page}] extracting...", end=" ", flush=True)

            try:
                kb = extract_kb(client, args.model, title, text)
                if kb:
                    insert_chunk(conn, cid, title, pdf_path, text, kb)
                    print(f"OK — {kb['topic']} | {', '.join(kb['tags'][:3])}")
                    total_ok += 1
                else:
                    insert_skipped_chunk(conn, cid, title, pdf_path, "empty_response")
                    print("SKIPPED — empty response")
                    total_skipped += 1
            except anthropic.RateLimitError as e:
                wait = int(getattr(e.response, "headers", {}).get("retry-after", "60"))
                print(f"rate limited — waiting {wait}s...", end=" ", flush=True)
                time.sleep(wait)
                try:
                    kb = extract_kb(client, args.model, title, text)
                    if kb:
                        insert_chunk(conn, cid, title, pdf_path, text, kb)
                        print(f"OK (retry)")
                        total_ok += 1
                    else:
                        insert_skipped_chunk(conn, cid, title, pdf_path, "empty_after_retry")
                        print("SKIPPED")
                        total_skipped += 1
                except Exception as e2:
                    insert_skipped_chunk(conn, cid, title, pdf_path, f"error: {e2}")
                    print(f"SKIPPED — {e2}")
                    total_skipped += 1
            except Exception as e:
                insert_skipped_chunk(conn, cid, title, pdf_path, f"error: {e}")
                print(f"SKIPPED — {e}")
                total_skipped += 1

            done_ids.add(cid)
            time.sleep(args.delay)

    conn.close()
    print(f"\n{'='*50}")
    print(f"Done. {total_ok} chunks extracted, {total_skipped} skipped.")
    print(f"Database: {db_path.resolve()}")


if __name__ == "__main__":
    main()
