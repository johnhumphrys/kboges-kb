#!/usr/bin/env python3
"""
MCP server exposing the Kboges KB to Claude Code.

Once running, Claude Code can search your training KB directly —
no separate API key or subscription needed.

Install:  pip install mcp
Run:      python kboges_mcp.py
Then add to Claude Code MCP config (see instructions printed on start).
"""

import json
import sqlite3
from pathlib import Path

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    raise SystemExit("Missing dependency: pip install mcp")

DB_PATH = Path(__file__).parent / "kb.sqlite"

mcp = FastMCP("kboges-kb")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_fts(conn: sqlite3.Connection) -> None:
    """Create FTS5 index on first use."""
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
            content_rowid='rowid'
        )
    """)
    # Populate if empty
    count = conn.execute("SELECT COUNT(*) FROM kb_fts").fetchone()[0]
    if count == 0:
        conn.execute("""
            INSERT INTO kb_fts(id, title, topic, summary, key_principles, tags, transcript)
            SELECT id, title, topic, summary, key_principles, tags, COALESCE(transcript,'')
            FROM videos
        """)
        conn.commit()


@mcp.tool()
def get_index() -> str:
    """
    CALL THIS FIRST before any search. Returns a complete index of everything
    in the Kboges KB so you know exactly what topics, tags, exercises, and
    videos are available before deciding what to search for.

    Returns: all topics, all tags, all exercise names, and all video titles.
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

    titles = conn.execute("SELECT title, topic FROM videos ORDER BY topic, title").fetchall()
    conn.close()

    out = {}

    out["topics"] = {t["topic"]: t["n"] for t in topics}

    out["tags"] = dict(sorted(all_tags.items(), key=lambda x: -x[1]))

    out["exercises"] = dict(sorted(all_exercises.items(), key=lambda x: -x[1]))

    out["videos"] = [{"title": r["title"], "topic": r["topic"]} for r in titles]

    out["usage_hint"] = (
        "Use search_kb(query) with any word from titles/tags/topics/exercises above. "
        "Use search_by_tag(tag) to filter by an exact tag. "
        "Use get_full_transcript(video_id) only if you need the complete original text."
    )

    return json.dumps(out, indent=2)


@mcp.tool()
def search_kb(query: str, limit: int = 8) -> str:
    """
    Search the Kboges training knowledge base by keyword or topic.
    Call get_index() first if you are unsure what terms to search for.
    Returns the most relevant video entries including summaries, principles, and exercises.

    Args:
        query: Search query — use terms from get_index() for best results
               (e.g. "front lever", "pull-up programming", "mindset consistency")
        limit: Number of results to return (default 8, max 20)
    """
    limit = min(limit, 20)
    conn = get_conn()
    ensure_fts(conn)

    rows = conn.execute("""
        SELECT v.id, v.title, v.topic, v.summary, v.key_principles,
               v.exercises, v.programming, v.notable_quotes, v.tags, v.url
        FROM kb_fts f
        JOIN videos v ON v.id = f.id
        WHERE kb_fts MATCH ?
        ORDER BY rank
        LIMIT ?
    """, (query, limit)).fetchall()

    if not rows:
        # Fallback: simple LIKE search on summary + transcript
        pattern = f"%{query}%"
        rows = conn.execute("""
            SELECT id, title, topic, summary, key_principles,
                   exercises, programming, notable_quotes, tags, url
            FROM videos
            WHERE summary LIKE ? OR transcript LIKE ? OR tags LIKE ? OR topic LIKE ?
            LIMIT ?
        """, (pattern, pattern, pattern, pattern, limit)).fetchall()

    conn.close()

    if not rows:
        return f"No results found for '{query}'. Try broader terms."

    results = []
    for r in rows:
        entry = {
            "title": r["title"],
            "url": r["url"],
            "topic": r["topic"],
            "summary": r["summary"],
            "key_principles": json.loads(r["key_principles"] or "[]"),
            "exercises": json.loads(r["exercises"] or "[]"),
            "programming": json.loads(r["programming"] or "{}"),
            "notable_quotes": json.loads(r["notable_quotes"] or "[]"),
            "tags": json.loads(r["tags"] or "[]"),
        }
        results.append(entry)

    return json.dumps(results, indent=2)


@mcp.tool()
def get_full_transcript(video_id: str) -> str:
    """
    Get the full transcript for a specific video by its ID.
    Use this when you need the complete original text, not just the summary.

    Args:
        video_id: The YouTube video ID (from search results)
    """
    conn = get_conn()
    row = conn.execute(
        "SELECT title, transcript, url FROM videos WHERE id = ?", (video_id,)
    ).fetchone()
    conn.close()

    if not row:
        return f"No video found with id '{video_id}'"

    return f"# {row['title']}\n{row['url']}\n\n{row['transcript']}"


@mcp.tool()
def list_topics() -> str:
    """
    List all topics and tags in the knowledge base with counts.
    Useful for understanding what's covered and finding search terms.
    """
    conn = get_conn()

    topics = conn.execute("""
        SELECT topic, COUNT(*) as count
        FROM videos
        GROUP BY topic
        ORDER BY count DESC
    """).fetchall()

    all_tags = conn.execute("SELECT tags FROM videos WHERE tags IS NOT NULL").fetchall()
    conn.close()

    tag_counts: dict[str, int] = {}
    for row in all_tags:
        for tag in json.loads(row["tags"] or "[]"):
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

    top_tags = sorted(tag_counts.items(), key=lambda x: -x[1])[:30]

    out = ["## Topics"]
    for t in topics:
        out.append(f"  {t['topic']}: {t['count']} videos")

    out.append("\n## Top Tags")
    for tag, count in top_tags:
        out.append(f"  {tag}: {count} videos")

    return "\n".join(out)


@mcp.tool()
def search_by_tag(tag: str, limit: int = 10) -> str:
    """
    Find all videos tagged with a specific keyword.

    Args:
        tag: Tag to search for (e.g. "pull-ups", "front-lever", "mindset")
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
        return f"No videos tagged '{tag}'. Use list_topics() to see available tags."

    results = []
    for r in rows:
        results.append({
            "id": r["id"],
            "title": r["title"],
            "topic": r["topic"],
            "summary": r["summary"],
            "tags": json.loads(r["tags"] or "[]"),
            "url": r["url"],
        })

    return json.dumps(results, indent=2)


if __name__ == "__main__":
    if not DB_PATH.exists():
        raise SystemExit(f"Database not found: {DB_PATH}\nRun merge_kb.py first.")

    count = sqlite3.connect(DB_PATH).execute("SELECT COUNT(*) FROM videos").fetchone()[0]

    print(f"Kboges KB MCP Server")
    print(f"Database: {DB_PATH} ({count} entries)")
    print()
    print("Add to Claude Code with:")
    print('  claude mcp add kboges-kb -- python "' + str(Path(__file__).resolve()) + '"')
    print()

    mcp.run(transport="stdio")
