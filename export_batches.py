#!/usr/bin/env python3
"""
Export transcripts from captions.json into numbered batch files for manual Claude processing.
Each batch file contains N transcripts as a JSON array ready to paste into Claude.

Usage:
    python export_batches.py                  # 15 videos per batch
    python export_batches.py --size 10
    python export_batches.py --skip-done      # skip videos already in kb.sqlite
"""

import argparse
import json
import sqlite3
from pathlib import Path

def get_done_ids(db_path: Path) -> set[str]:
    if not db_path.exists():
        return set()
    conn = sqlite3.connect(db_path)
    ids = {row[0] for row in conn.execute("SELECT id FROM videos")}
    conn.close()
    return ids

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="captions.json")
    parser.add_argument("--db", default="kb.sqlite")
    parser.add_argument("--size", type=int, default=15, help="Videos per batch")
    parser.add_argument("--skip-done", action="store_true", help="Skip already-processed videos")
    parser.add_argument("--outdir", default="batches")
    args = parser.parse_args()

    captions = json.loads(Path(args.input).read_text(encoding="utf-8"))
    videos = captions.get("videos", [])

    if args.skip_done:
        done = get_done_ids(Path(args.db))
        videos = [v for v in videos if v["id"] not in done]
        print(f"Skipping {len(captions['videos']) - len(videos)} already done")

    out = Path(args.outdir)
    out.mkdir(exist_ok=True)

    batches = [videos[i:i+args.size] for i in range(0, len(videos), args.size)]

    for n, batch in enumerate(batches, 1):
        entries = [{"id": v["id"], "title": v["title"],
                    "url": v["url"], "upload_date": v.get("upload_date",""),
                    "caption_type": v.get("caption_type",""), "transcript": v["transcript"]}
                   for v in batch]
        path = out / f"batch_{n:03d}.json"
        path.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{len(videos)} videos → {len(batches)} batches of {args.size} in ./{args.outdir}/")
    print(f"Paste each batch file's contents into Claude along with the system prompt.")

if __name__ == "__main__":
    main()
