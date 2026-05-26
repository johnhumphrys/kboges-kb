#!/usr/bin/env python3
"""
Extract closed captions from all videos in a YouTube channel.

Usage:
    python extract_captions.py <channel_url> [options]

Examples:
    python extract_captions.py https://www.youtube.com/@Kboges
    python extract_captions.py https://www.youtube.com/@Kboges --cookies cookies.txt
    python extract_captions.py https://www.youtube.com/@Kboges --delay 3 --limit 50
"""

import argparse
import json
import sys
import time
from pathlib import Path

try:
    import yt_dlp
except ImportError:
    sys.exit("Missing dependency: pip install yt-dlp")

try:
    from youtube_transcript_api import (
        YouTubeTranscriptApi,
        NoTranscriptFound,
        TranscriptsDisabled,
        VideoUnavailable,
    )
except ImportError:
    sys.exit("Missing dependency: pip install youtube-transcript-api")

RATE_LIMIT_MARKERS = ("blocking", "ip", "too many", "requestblocked", "ipblocked")


def is_rate_limit_error(exc: Exception) -> bool:
    return any(m in str(exc).lower() for m in RATE_LIMIT_MARKERS)


def get_channel_videos(channel_url: str, limit: int | None) -> list[dict]:
    """Return a list of {id, title, upload_date} dicts for all channel videos."""
    ydl_opts = {
        "extract_flat": True,
        "quiet": True,
        "no_warnings": True,
        "playlistend": limit,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(channel_url, download=False)

    entries = info.get("entries", [])
    if entries and isinstance(entries[0], dict) and "entries" in entries[0]:
        entries = [v for p in entries for v in (p.get("entries") or [])]

    videos = []
    for e in entries:
        if e and e.get("id"):
            videos.append({
                "id": e["id"],
                "title": e.get("title", "Unknown"),
                "upload_date": e.get("upload_date", ""),
            })
    return videos[:limit] if limit else videos


def fetch_transcript(api: YouTubeTranscriptApi, video_id: str, lang: str,
                     retries: int = 3) -> tuple[str | None, str]:
    """
    Fetch transcript with exponential backoff on rate-limit errors.
    Returns (text, caption_type).
    """
    for attempt in range(retries):
        try:
            transcript_list = api.list(video_id)
            break
        except TranscriptsDisabled:
            return None, "captions_disabled"
        except VideoUnavailable:
            return None, "video_unavailable"
        except Exception as e:
            if is_rate_limit_error(e) and attempt < retries - 1:
                wait = 10 * 2 ** attempt  # 10s, 20s, 40s
                print(f"  Rate limited — waiting {wait}s before retry {attempt + 2}/{retries}...")
                time.sleep(wait)
            else:
                return None, f"error: {e}"
    else:
        return None, "rate_limited_after_retries"

    transcript = None
    caption_type = None

    try:
        transcript = transcript_list.find_manually_created_transcript([lang])
        caption_type = "manual"
    except NoTranscriptFound:
        pass

    if transcript is None:
        try:
            transcript = transcript_list.find_generated_transcript([lang])
            caption_type = "auto"
        except NoTranscriptFound:
            try:
                available = list(transcript_list)
                if available:
                    transcript = available[0]
                    caption_type = f"auto ({transcript.language_code})"
            except Exception:
                pass

    if transcript is None:
        return None, "no_transcript_found"

    try:
        entries = transcript.fetch()
        text = " ".join(e.text.replace("\n", " ") for e in entries)
        return text, caption_type
    except Exception as e:
        if is_rate_limit_error(e):
            return None, "rate_limited_on_fetch"
        return None, f"fetch_error: {e}"


def main():
    parser = argparse.ArgumentParser(description="Extract YouTube channel captions to JSON.")
    parser.add_argument("channel_url", help="YouTube channel URL (@handle, /channel/ID, or /c/name)")
    parser.add_argument("--lang", default="en", help="Preferred caption language code (default: en)")
    parser.add_argument("--output", default="captions.json", help="Output file (default: captions.json)")
    parser.add_argument("--limit", type=int, default=None, help="Max videos to process")
    parser.add_argument("--delay", type=float, default=2.0, help="Seconds between requests (default: 2.0)")
    parser.add_argument(
        "--cookies",
        default=None,
        help="Path to a cookies.txt file (Netscape format) to bypass IP blocks. "
             "Export from Chrome/Firefox with the 'Get cookies.txt LOCALLY' extension.",
    )
    args = parser.parse_args()

    output_path = Path(args.output)

    if args.cookies:
        import http.cookiejar
        import requests
        cookies_path = Path(args.cookies)
        if not cookies_path.exists():
            sys.exit(f"Cookies file not found: {cookies_path}")
        session = requests.Session()
        cj = http.cookiejar.MozillaCookieJar(str(cookies_path))
        cj.load(ignore_discard=True, ignore_expires=True)
        session.cookies = cj
        api = YouTubeTranscriptApi(http_client=session)
        print(f"Using cookies from: {cookies_path}")
    else:
        api = YouTubeTranscriptApi()

    print(f"Fetching video list from: {args.channel_url}")
    videos = get_channel_videos(args.channel_url, args.limit)
    print(f"Found {len(videos)} videos to process")

    # Resume: load any previously saved progress
    results = []
    skipped = []
    done_ids: set[str] = set()

    if output_path.exists():
        try:
            saved = json.loads(output_path.read_text(encoding="utf-8"))
            results = saved.get("videos", [])
            skipped = saved.get("skipped_videos", [])
            done_ids = {v["id"] for v in results} | {v["id"] for v in skipped}
            if done_ids:
                print(f"Resuming — {len(done_ids)} already done, {len(videos) - len(done_ids)} remaining\n")
        except Exception:
            print("Could not read existing output file — starting fresh\n")
    else:
        print()

    def save():
        output = {
            "channel": args.channel_url,
            "lang": args.lang,
            "total_videos": len(videos),
            "extracted": len(results),
            "skipped": len(skipped),
            "skipped_videos": skipped,
            "videos": results,
        }
        output_path.write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")

    for i, video in enumerate(videos, 1):
        video_id = video["id"]
        title = video["title"]
        url = f"https://www.youtube.com/watch?v={video_id}"

        if video_id in done_ids:
            print(f"[{i}/{len(videos)}] ALREADY DONE — {title}")
            continue

        print(f"[{i}/{len(videos)}] {title}")

        text, caption_type = fetch_transcript(api, video_id, args.lang)

        if text:
            results.append({
                "id": video_id,
                "title": title,
                "url": url,
                "upload_date": video["upload_date"],
                "caption_type": caption_type,
                "transcript": text,
            })
            print(f"  OK ({caption_type})")
        else:
            skipped.append({"id": video_id, "title": title, "url": url, "reason": caption_type})
            print(f"  SKIPPED — {caption_type}")

        done_ids.add(video_id)
        save()

        if i < len(videos):
            time.sleep(args.delay)

    print(f"\n{'='*50}")
    print(f"Done. {len(results)} transcripts extracted, {len(skipped)} skipped.")
    print(f"Output: {output_path.resolve()}")


if __name__ == "__main__":
    main()
