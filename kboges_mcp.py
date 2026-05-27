#!/usr/bin/env python3
"""
MCP server exposing the Kboges KB to Claude Code.

Install:  pip install mcp
Run:      python kboges_mcp.py
Register: claude mcp add kboges-kb -- python3 "/path/to/kboges_mcp.py"
"""

import json
import re
import sqlite3
from pathlib import Path

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    raise SystemExit("Missing dependency: pip install mcp")

DB_PATH = Path(__file__).parent / "kb.sqlite"

mcp = FastMCP("kboges-kb")

# ---------------------------------------------------------------------------
# Synonym expansion — maps query terms to additional search terms
# ---------------------------------------------------------------------------
SYNONYMS: dict[str, list[str]] = {
    "auto-regulation":    ["physiological hygiene", "autoregulation"],
    "autoregulation":     ["physiological hygiene", "auto-regulation"],
    "physiological hygiene": ["autoregulation", "auto-regulation"],
    "rest":               ["recovery", "rest days", "deload"],
    "rest days":          ["recovery", "active recovery"],
    "recovery":           ["rest", "active recovery", "deload"],
    "endurance":          ["conditioning", "cardio", "work capacity"],
    "endurance athlete":  ["conditioning", "cardio", "runner", "running"],
    "runner":             ["running", "cardio", "conditioning"],
    "running":            ["cardio", "conditioning", "runner"],
    "hybrid":             ["conditioning", "cardio", "strength"],
    "hybrid training":    ["conditioning", "strength", "cardio"],
    "fatigue":            ["recovery", "volume", "overtraining", "deload"],
    "overtraining":       ["fatigue", "recovery", "volume"],
    "beginner":           ["newbie", "starting out", "new"],
    "intermediate":       ["adept", "progress"],
    "straight arm":       ["straight-arm", "planche", "front lever"],
    "straight-arm":       ["planche", "front lever", "skill work"],
    "planche":            ["straight-arm", "skill work", "push"],
    "front lever":        ["straight-arm", "skill work", "pulling"],
    "muscle up":          ["muscle-up", "pulling", "skill"],
    "muscle-up":          ["muscle up", "pulling", "skill"],
    "splits":             ["split training", "flexibility", "mobility"],
    "flexibility":        ["mobility", "stretching", "range of motion"],
    "mobility":           ["flexibility", "stretching", "range of motion"],
    "injury":             ["connective tissue", "tendon", "elbow", "shoulder", "pain"],
    "injury prevention":  ["connective tissue", "volume", "technique"],
    "technique":          ["form", "cues", "mechanics"],
    "form":               ["technique", "cues", "mechanics"],
    "diet":               ["nutrition", "eating", "calories", "protein"],
    "nutrition":          ["diet", "eating", "calories", "protein"],
    "fat loss":           ["body composition", "nutrition", "conditioning"],
    "weight loss":        ["fat loss", "body composition", "nutrition"],
    "aesthetics":         ["body composition", "muscle", "physique"],
    "body composition":   ["aesthetics", "fat loss", "muscle"],
    "frequency":          ["daily", "how often", "sessions per week"],
    "volume":             ["sets", "reps", "total work"],
    "deload":             ["rest", "recovery", "back off"],
    "greasing the groove": ["frequency", "daily practice", "submax"],
    "gtg":                ["greasing the groove", "frequency", "daily"],
    "submax":             ["greasing the groove", "sub-maximal", "frequency"],
    "isometrics":         ["isometric", "holds", "static"],
    "negatives":          ["eccentrics", "slow negatives", "lowering"],
    "eccentrics":         ["negatives", "slow negatives", "lowering"],
    "pull up":            ["pull-up", "pullup", "pulling", "chin up"],
    "pull-up":            ["pull up", "pullup", "pulling", "back"],
    "chin up":            ["chin-up", "pull up", "biceps", "pulling"],
    "push up":            ["push-up", "pushup", "chest", "pushing"],
    "dip":                ["dips", "pushing", "chest", "triceps"],
    "squat":              ["squats", "legs", "pistol", "leg training"],
    "pistol":             ["pistol squat", "single leg", "legs"],
    "row":                ["rows", "pulling", "back"],
    "mindset":            ["consistency", "motivation", "patience", "long term"],
    "consistency":        ["mindset", "habits", "long term", "discipline"],
}


def expand_query(query: str) -> list[str]:
    """Return the original query plus any synonym expansions."""
    q = query.lower().strip()
    terms = [query]
    for key, expansions in SYNONYMS.items():
        if key in q:
            terms.extend(expansions)
    return list(dict.fromkeys(terms))  # deduplicate, preserve order


def build_fts_query(query: str) -> str:
    """
    Convert a natural language query into an FTS5 MATCH expression.
    - Single word  → word*  (prefix match)
    - Multi-word   → "word1 word2"  (phrase match)
    - Falls back to individual terms if phrase fails
    """
    words = query.strip().split()
    if len(words) == 1:
        return f"{words[0]}*"
    else:
        # Phrase match — most precise for multi-word
        return f'"{query}"'


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_fts(conn: sqlite3.Connection) -> None:
    """Create FTS5 index on first use, rebuild if stale."""
    conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(
            id UNINDEXED,
            title,
            topic,
            summary,
            key_principles,
            tags,
            transcript,
            content='videos',
            content_rowid='rowid',
            tokenize='unicode61'
        )
    """)
    fts_count = conn.execute("SELECT COUNT(*) FROM kb_fts").fetchone()[0]
    vid_count = conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    if fts_count != vid_count:
        # External-content FTS5: must rebuild via the 'rebuild' command so FTS
        # rowids stay aligned with videos.rowid. A plain INSERT...SELECT assigns
        # contiguous rowids that break ranked MATCH once videos has rowid gaps
        # (INSERT OR REPLACE churn from imports/retags leaves gaps).
        conn.execute("INSERT INTO kb_fts(kb_fts) VALUES('rebuild')")
        conn.commit()


def fmt_results(rows) -> list[dict]:
    return [{
        "title":          r["title"],
        "url":            r["url"],
        "topic":          r["topic"],
        "summary":        r["summary"],
        "key_principles": json.loads(r["key_principles"] or "[]"),
        "exercises":      json.loads(r["exercises"] or "[]"),
        "programming":    json.loads(r["programming"] or "{}"),
        "notable_quotes": json.loads(r["notable_quotes"] or "[]"),
        "tags":           json.loads(r["tags"] or "[]"),
    } for r in rows]


def fts_search(conn, fts_query: str, limit: int):
    try:
        return conn.execute("""
            SELECT v.id, v.title, v.topic, v.summary, v.key_principles,
                   v.exercises, v.programming, v.notable_quotes, v.tags, v.url
            FROM kb_fts f
            JOIN videos v ON v.id = f.id
            WHERE kb_fts MATCH ?
            ORDER BY rank
            LIMIT ?
        """, (fts_query, limit)).fetchall()
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def get_index() -> str:
    """
    CALL THIS FIRST before any search. Returns a complete index of everything
    in the Kboges KB — all topics, tags, exercise names, and video titles —
    so you know exactly what's searchable before deciding what to query.
    """
    conn = get_conn()

    topics = conn.execute("""
        SELECT topic, COUNT(*) as n FROM videos GROUP BY topic ORDER BY n DESC
    """).fetchall()

    all_tags: dict[str, int] = {}
    all_exercises: dict[str, int] = {}
    for row in conn.execute("SELECT tags, exercises FROM videos"):
        for tag in json.loads(row["tags"] or "[]"):
            all_tags[tag] = all_tags.get(tag, 0) + 1
        for ex in json.loads(row["exercises"] or "[]"):
            name = ex.get("name", "")
            if name:
                all_exercises[name] = all_exercises.get(name, 0) + 1

    titles = conn.execute(
        "SELECT title, topic FROM videos ORDER BY topic, title"
    ).fetchall()
    conn.close()

    return json.dumps({
        "total_entries": sum(t["n"] for t in topics),
        "topics":    {t["topic"]: t["n"] for t in topics},
        "tags":      dict(sorted(all_tags.items(), key=lambda x: -x[1])),
        "exercises": dict(sorted(all_exercises.items(), key=lambda x: -x[1])),
        "videos":    [{"title": r["title"], "topic": r["topic"]} for r in titles],
        "synonyms_supported": list(SYNONYMS.keys()),
        "usage": (
            "search_kb(query) — full-text search with synonym expansion. "
            "search_by_topic(topic) — all videos in a topic category. "
            "search_by_tag(tag) — filter by exact tag. "
            "get_programming_summary(goal) — synthesised view for a training goal. "
            "get_full_transcript(video_id) — complete original transcript."
        ),
    }, indent=2)


@mcp.tool()
def search_kb(query: str, limit: int = 8) -> str:
    """
    Full-text search across the Kboges KB with automatic synonym expansion.
    Handles multi-word queries, partial words, and conceptual aliases.
    Call get_index() first if unsure what terms exist.

    Args:
        query: Natural language query — synonyms are expanded automatically.
               Examples: "front lever", "auto-regulation", "endurance athlete",
               "injury prevention", "fat loss", "greasing the groove"
        limit: Results to return (default 8, max 20)
    """
    limit = min(limit, 20)
    conn = get_conn()
    ensure_fts(conn)

    expanded = expand_query(query)
    seen_ids: set = set()
    results = []

    for term in expanded:
        if len(results) >= limit:
            break

        # Try phrase/prefix FTS match
        fts_q = build_fts_query(term)
        rows = fts_search(conn, fts_q, limit - len(results))

        # If phrase match found nothing, try individual words joined with OR
        if not rows and len(term.split()) > 1:
            or_query = " OR ".join(f"{w}*" for w in term.split() if len(w) > 2)
            if or_query:
                rows = fts_search(conn, or_query, limit - len(results))

        for r in rows:
            if r["id"] not in seen_ids:
                seen_ids.add(r["id"])
                results.append(r)

    # Final fallback: LIKE search on transcript + summary
    if not results:
        pattern = f"%{query}%"
        rows = conn.execute("""
            SELECT id, title, topic, summary, key_principles,
                   exercises, programming, notable_quotes, tags, url
            FROM videos
            WHERE summary LIKE ? OR transcript LIKE ? OR tags LIKE ? OR topic LIKE ?
            LIMIT ?
        """, (pattern, pattern, pattern, pattern, limit)).fetchall()
        results = list(rows)

    conn.close()

    if not results:
        hints = expand_query(query)
        return (f"No results for '{query}'. "
                f"Synonyms tried: {hints[1:4]}. "
                f"Try get_index() to see all available terms.")

    return json.dumps(fmt_results(results), indent=2)


@mcp.tool()
def search_by_topic(topic: str, limit: int = 30) -> str:
    """
    Return all videos in a specific topic category.
    More reliable than tag matching for broad topic queries.
    Use get_index() to see the exact topic names available.

    Available topics: programming, mindset, pull training, push training,
                      leg training, skill work, nutrition, mobility, unknown

    Args:
        topic: Exact or partial topic name (case-insensitive)
        limit: Max results (default 30, returns all matching)
    """
    conn = get_conn()
    rows = conn.execute("""
        SELECT id, title, topic, summary, key_principles,
               exercises, programming, notable_quotes, tags, url
        FROM videos
        WHERE LOWER(topic) LIKE LOWER(?)
        ORDER BY title
        LIMIT ?
    """, (f"%{topic}%", limit)).fetchall()
    conn.close()

    if not rows:
        return (f"No videos found for topic '{topic}'. "
                f"Use get_index() to see exact topic names.")

    return json.dumps({
        "topic": topic,
        "count": len(rows),
        "videos": fmt_results(rows),
    }, indent=2)


@mcp.tool()
def get_programming_summary(goal: str) -> str:
    """
    Returns a synthesised view across multiple videos relevant to a training goal.
    Aggregates principles, exercises, and programming details from the most
    relevant entries so you get a complete picture in one call.

    Args:
        goal: Training goal or context, e.g.:
              "beginner pull-up program"
              "endurance athlete strength maintenance"
              "fat loss while keeping muscle"
              "front lever progression"
              "daily training with busy schedule"
              "injury prevention for heavy pullers"
    """
    conn = get_conn()
    ensure_fts(conn)

    # Collect results from multiple angles
    expanded = expand_query(goal)
    seen_ids: set = set()
    all_rows = []

    for term in expanded[:5]:  # cap at 5 expansions
        fts_q = build_fts_query(term)
        rows = fts_search(conn, fts_q, 6)
        if not rows and len(term.split()) > 1:
            or_q = " OR ".join(f"{w}*" for w in term.split() if len(w) > 2)
            rows = fts_search(conn, or_q, 6) if or_q else []
        for r in rows:
            if r["id"] not in seen_ids and len(all_rows) < 12:
                seen_ids.add(r["id"])
                all_rows.append(r)

    conn.close()

    if not all_rows:
        return f"No relevant content found for goal: '{goal}'. Try search_kb() with specific terms."

    # Aggregate across all matched videos
    all_principles: list[str] = []
    all_exercises: dict[str, list[str]] = {}
    programming_notes: list[str] = []
    quotes: list[str] = []
    sources: list[dict] = []

    for r in all_rows:
        principles = json.loads(r["key_principles"] or "[]")
        all_principles.extend(principles)

        for ex in json.loads(r["exercises"] or "[]"):
            name = ex.get("name", "")
            cues = ex.get("cues", [])
            if name:
                if name not in all_exercises:
                    all_exercises[name] = []
                all_exercises[name].extend(cues)

        prog = json.loads(r["programming"] or "{}")
        parts = [v for v in prog.values() if v]
        if parts:
            programming_notes.append(f"{r['title']}: {' | '.join(parts)}")

        quotes.extend(json.loads(r["notable_quotes"] or "[]")[:1])

        sources.append({"title": r["title"], "url": r["url"], "topic": r["topic"]})

    # Deduplicate principles (exact matches)
    seen_p: set = set()
    unique_principles = []
    for p in all_principles:
        if p.lower() not in seen_p:
            seen_p.add(p.lower())
            unique_principles.append(p)

    return json.dumps({
        "goal": goal,
        "sources_used": len(sources),
        "key_principles": unique_principles[:15],
        "exercises": {k: list(dict.fromkeys(v)) for k, v in all_exercises.items()},
        "programming_notes": programming_notes[:6],
        "notable_quotes": quotes[:4],
        "sources": sources,
    }, indent=2)


@mcp.tool()
def search_by_tag(tag: str, limit: int = 10) -> str:
    """
    Find all videos with a specific tag. Use get_index() to see all available tags.

    Args:
        tag: Tag to filter by (e.g. "pull-ups", "front-lever", "mindset", "consistency")
        limit: Max results to return
    """
    conn = get_conn()
    rows = conn.execute("""
        SELECT id, title, topic, summary, tags, url
        FROM videos
        WHERE tags LIKE ?
        LIMIT ?
    """, (f"%{tag}%", limit)).fetchall()
    conn.close()

    if not rows:
        return f"No videos tagged '{tag}'. Use get_index() to see all tags."

    return json.dumps([{
        "id": r["id"],
        "title": r["title"],
        "topic": r["topic"],
        "summary": r["summary"],
        "tags": json.loads(r["tags"] or "[]"),
        "url": r["url"],
    } for r in rows], indent=2)


@mcp.tool()
def get_full_transcript(video_id: str) -> str:
    """
    Get the full original transcript for a video by its ID.
    Use only when you need the complete text — summaries are usually sufficient.

    Args:
        video_id: YouTube video ID from search results
    """
    conn = get_conn()
    row = conn.execute(
        "SELECT title, transcript, url FROM videos WHERE id = ?", (video_id,)
    ).fetchone()
    conn.close()

    if not row:
        return f"No video found with id '{video_id}'"

    return f"# {row['title']}\n{row['url']}\n\n{row['transcript']}"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if not DB_PATH.exists():
        raise SystemExit(f"Database not found: {DB_PATH}\nRun merge_kb.py first.")

    count = sqlite3.connect(DB_PATH).execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    print(f"Kboges KB MCP Server — {count} entries")
    print(f"Database: {DB_PATH}")
    print()
    print("Register with:")
    print(f'  claude mcp add kboges-kb -- python3 "{Path(__file__).resolve()}"')
    print()

    mcp.run(transport="stdio")
