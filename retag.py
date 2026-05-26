#!/usr/bin/env python3
"""
Enrich tags on existing KB entries by scanning transcripts for known concepts.
Adds missing tags without removing existing ones. Safe to re-run.

Usage:
    python retag.py
    python retag.py --db kb.sqlite --dry-run
"""

import argparse
import json
import re
import sqlite3
from pathlib import Path

# ---------------------------------------------------------------------------
# Keyword rules — (tag_to_add, [patterns_that_trigger_it])
# Each pattern is matched case-insensitively against the full transcript + summary.
# ---------------------------------------------------------------------------
TAG_RULES: list[tuple[str, list[str]]] = [
    # Athlete types
    ("endurance-athlete",   [r"endurance athlete", r"runner", r"running", r"triathlete",
                              r"cyclist", r"marathon", r"sport outside", r"sport specific"]),
    ("hybrid-training",     [r"hybrid", r"powerlifting", r"barbell.*bodyweight",
                              r"bodyweight.*barbell", r"weightlifting.*calisthenics"]),
    ("split-training",      [r"upper.lower", r"push.pull.legs?\b", r"\bPPL\b",
                              r"split training", r"training split"]),

    # Training concepts
    ("auto-regulation",     [r"auto.?regulat", r"physiological hygiene", r"listen to your body",
                              r"how you feel", r"adjust based on"]),
    ("greasing-the-groove", [r"grease the groove", r"greasing the groove", r"\bGTG\b",
                              r"throughout the day", r"multiple times a day"]),
    ("submax",              [r"sub.?max", r"submaximal", r"half your max", r"50.?%.*max",
                              r"far from failure", r"nowhere near failure"]),
    ("daily-training",      [r"train every day", r"daily training", r"train daily",
                              r"every day", r"7 days"]),
    ("deload",              [r"deload", r"back.?off week", r"reduced volume", r"easy week"]),
    ("active-recovery",     [r"active recovery", r"light movement", r"easy day", r"recovery day"]),

    # Injury / health
    ("injury-prevention",   [r"injury prevention", r"stay injury", r"avoid injury",
                              r"connective tissue", r"tendon health", r"elbow health"]),
    ("shoulder-health",     [r"shoulder health", r"rotator cuff", r"shoulder pain",
                              r"shoulder impingement"]),
    ("longevity",           [r"long.?term", r"train forever", r"lifelong", r"sustainable",
                              r"train for life", r"years from now"]),

    # Movement / skill
    ("front-lever",         [r"front lever"]),
    ("planche",             [r"planche"]),
    ("muscle-up",           [r"muscle.?up"]),
    ("straight-arm",        [r"straight.?arm", r"planche", r"front lever"]),
    ("isometrics",          [r"isometric", r"static hold", r"\bhold\b.*strength"]),
    ("eccentrics",          [r"eccentric", r"negative rep", r"slow.*lower", r"lower.*slowly"]),
    ("full-rom",            [r"full range", r"full ROM", r"dead hang", r"lockout",
                              r"complete range"]),

    # Body composition
    ("fat-loss",            [r"fat loss", r"lose fat", r"body fat", r"leaner",
                              r"weight loss", r"lose weight"]),
    ("body-composition",    [r"body composition", r"aesthetics", r"lean.*muscl",
                              r"muscl.*lean", r"physique"]),

    # Programming
    ("high-frequency",      [r"high frequency", r"train.*daily", r"every day",
                              r"multiple.*week", r"6.*week", r"7.*week"]),
    ("volume",              [r"\bvolume\b", r"total reps", r"weekly sets",
                              r"how much.*train"]),
    ("rep-range",           [r"rep range", r"repetition range", r"high rep", r"low rep",
                              r"\d+.?\d+ reps"]),
    ("emom",                [r"\bEMOM\b", r"every minute on the minute"]),
    ("work-capacity",       [r"work capacity", r"conditioning", r"endurance",
                              r"cardiovascular"]),

    # Mindset
    ("patience",            [r"patience", r"patient", r"takes time", r"long.?term",
                              r"years", r"slow.*progress"]),
    ("beginner",            [r"\bbeginner\b", r"just starting", r"new to training",
                              r"newbie", r"starting out"]),
    ("advanced",            [r"\badvanced\b", r"experienced.*train", r"years of training",
                              r"intermediate to advanced"]),
]


def scan_text(text: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if re.search(pat, text, re.IGNORECASE):
            return True
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="kb.sqlite")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would change without writing")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        raise SystemExit(f"DB not found: {db_path}")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    rows = conn.execute(
        "SELECT id, title, tags, summary, transcript FROM videos"
    ).fetchall()

    total_updated = 0
    total_tags_added = 0

    for row in rows:
        existing_tags = set(json.loads(row["tags"] or "[]"))
        text = f"{row['summary'] or ''} {row['transcript'] or ''}"

        new_tags = set()
        for tag, patterns in TAG_RULES:
            if tag not in existing_tags and scan_text(text, patterns):
                new_tags.add(tag)

        if new_tags:
            merged = sorted(existing_tags | new_tags)
            total_tags_added += len(new_tags)
            total_updated += 1

            if args.dry_run:
                print(f"  {row['title'][:55]}")
                print(f"    + {sorted(new_tags)}")
            else:
                conn.execute(
                    "UPDATE videos SET tags = ? WHERE id = ?",
                    (json.dumps(merged), row["id"])
                )

    if not args.dry_run:
        conn.commit()

    conn.close()

    action = "Would update" if args.dry_run else "Updated"
    print(f"\n{action} {total_updated} videos, added {total_tags_added} tags.")
    if args.dry_run:
        print("Run without --dry-run to apply changes.")
    else:
        print("FTS index will rebuild automatically on next search.")


if __name__ == "__main__":
    main()
