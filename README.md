# Kboges Knowledge Base

A searchable knowledge base of @Kboges (Kyle Boggeman) bodyweight training content,
queryable directly from Claude Code via MCP — no extra subscription needed.

---

## What's in the box

| File | Purpose |
|------|---------|
| `kboges_mcp.py` | MCP server — Claude Code queries this |
| `kb.sqlite` | The database (198 videos + any PDFs) |
| `status.py` | Show what's been processed and when |
| `extract_captions.py` | Pull transcripts from a YouTube channel |
| `build_kb.py` | Enrich transcripts via Claude API (needs API key) |
| `import_kb_json.py` | Import a pre-enriched JSON file into the DB |
| `ingest_docs.py` | Import PDF documents into the DB |
| `export_batches.py` | Export transcript batches for manual Claude processing |
| `merge_kb.py` | Merge manual enrichment files into the DB |

---

## Setup on a new laptop

You only need two files to run the MCP server:
- `kboges_mcp.py`
- `kb.sqlite`

Put them in the same folder, then:

```bash
# 1. Install Python dependency
pip install mcp

# 2. Register the MCP server with Claude Code
claude mcp add kboges-kb -- python "/path/to/kboges_mcp.py"

# 3. Restart Claude Code — the KB is now available
```

---

## Using the KB in Claude Code

Once registered, just ask Claude Code questions in natural language:

```
"What does Kboges say about front lever progression?"
"What's his recommended programming for pull-up beginners?"
"Search the KB for anything about injury prevention"
"What exercises does he recommend for push training?"
"List all topics covered in the KB"
```

Claude Code will call the MCP tools automatically and answer from your KB.

---

## Adding more YouTube videos

### Option A — Via Claude API (needs Anthropic API key, ~$1-2 for a full channel)

```bash
# 1. Extract transcripts from a channel or new videos
python extract_captions.py https://www.youtube.com/@Kboges --output new_captions.json

# 2. Enrich and import in one step
python build_kb.py --input new_captions.json --model claude-haiku-4-5
```

### Option B — Via Claude.ai (free with subscription, manual)

```bash
# 1. Export transcripts as batch files
python export_batches.py --input new_captions.json --skip-done --size 100

# 2. For each file in batches/:
#    - Open claude.ai with Opus
#    - Paste the SYSTEM PROMPT (see below) then the batch file contents
#    - Save Claude's output as out_001.json, out_002.json, etc.

# 3. Import each output
python import_kb_json.py out_001.json
```

#### System prompt for manual Claude processing

```
You are a knowledge extraction assistant for bodyweight strength training content from @Kboges (Kyle Boggeman), a coach known for:
- Minimalist high-frequency training: pull/push/legs, often daily
- Fundamental movements: pull-ups, dips, push-ups, rows, pistol squats
- Straight-arm strength: front lever, planche progressions
- Skill over volume: quality reps, full ROM, slow eccentrics
- Simple programming: greasing the groove, sub-maximal effort, daily practice
- Mindset: consistency, patience, long-term thinking

I will give you a JSON array of videos. For EACH video, extract structured knowledge and return a single JSON array containing one object per video. Each object must have ALL of these fields:

{
  "id": "<copy from input>",
  "title": "<copy from input>",
  "url": "<copy from input>",
  "upload_date": "<copy from input>",
  "caption_type": "<copy from input>",
  "transcript": "<copy from input>",
  "topic": "primary topic (e.g. pull training, push training, leg training, programming, mindset, nutrition, mobility, skill work)",
  "summary": "2-3 sentence summary of the video's main point",
  "key_principles": ["actionable principles stated in the video"],
  "exercises": [{"name": "exercise name", "cues": ["form cues mentioned"]}],
  "programming": {"sets": "or null", "reps": "or null", "frequency": "or null", "other": "or null"},
  "notable_quotes": ["1-3 direct quotes worth preserving verbatim"],
  "tags": ["2-5 keyword tags for retrieval"]
}

Rules:
- Only include information actually stated in the transcript — do not invent or infer
- Return ONLY the JSON array, no preamble, no explanation, no markdown code fences
- Process every video in the input, in order
```

---

## Adding PDF documents

```bash
pip install pypdf

# Single file
python ingest_docs.py training_guide.pdf

# Whole folder
python ingest_docs.py docs/

# Larger chunks for dense documents
python ingest_docs.py program.pdf --chunk-size 5
```

---

## Checking what's been processed

```bash
python status.py
```

This shows:
- Total videos and documents in the DB
- Breakdown by topic and source
- Recently added entries
- Skipped/failed entries

---

## MCP tools available to Claude Code

| Tool | What it does |
|------|-------------|
| `search_kb(query, limit)` | Full-text search across all content |
| `get_full_transcript(video_id)` | Fetch complete original transcript |
| `list_topics()` | All topics and tags with counts |
| `search_by_tag(tag, limit)` | Filter entries by tag |

---

## Workflow diagram

```
YouTube channel
      │
extract_captions.py  ──→  captions.json
      │
      ├── build_kb.py (API key)  ──┐
      │                            │
      └── export_batches.py        │
             │                     │
         claude.ai (manual)        │
             │                     │
         import_kb_json.py  ───────┤
                                   │
PDFs ──→ ingest_docs.py  ──────────┤
                                   ▼
                              kb.sqlite
                                   │
                           kboges_mcp.py
                                   │
                            Claude Code
```
