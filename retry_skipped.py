#!/usr/bin/env python3
"""
Retry fetching transcripts for rate-limited videos from captions.json.

Usage:
    python retry_skipped.py --cookies cookies.txt
    python retry_skipped.py --cookies cookies.txt --delay 3
"""

import argparse
import http.cookiejar
import json
import sys
import time
from pathlib import Path

try:
    import requests
    from youtube_transcript_api import (
        YouTubeTranscriptApi, NoTranscriptFound, TranscriptsDisabled, VideoUnavailable,
    )
except ImportError:
    sys.exit("Missing dependency: pip install youtube-transcript-api requests")

RETRYABLE = {"rate_limited_on_fetch", "rate_limited_after_retries"}
RATE_LIMIT_MARKERS = ("blocking", "ip", "too many", "requestblocked", "ipblocked")


def is_rate_limit_error(exc):
    return any(m in str(exc).lower() for m in RATE_LIMIT_MARKERS)


def fetch_transcript(api, video_id, lang="en"):
    try:
        transcript_list = api.list(video_id)
    except TranscriptsDisabled:
        return None, "captions_disabled"
    except VideoUnavailable:
        return None, "video_unavailable"
    except Exception as e:
        return None, f"error: {e}"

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
        return None, f"fetch_error: {e}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="captions.json",
                        help="captions.json file (default: looks on Desktop)")
    parser.add_argument("--cookies", required=True, help="Path to cookies.txt")
    parser.add_argument("--lang", default="en")
    parser.add_argument("--delay", type=float, default=3.0)
    args = parser.parse_args()

    # Find captions.json — check script dir and Desktop
    input_path = Path(args.input)
    if not input_path.exists():
        desktop = Path.home() / "Desktop" / "captions.json"
        if desktop.exists():
            input_path = desktop
        else:
            sys.exit(f"captions.json not found. Pass --input <path>")

    cookies_path = Path(args.cookies)
    if not cookies_path.exists():
        sys.exit(f"Cookies file not found: {cookies_path}")

    # Set up API with cookies
    session = requests.Session()
    cj = http.cookiejar.MozillaCookieJar(str(cookies_path))
    cj.load(ignore_discard=True, ignore_expires=True)
    session.cookies = cj
    api = YouTubeTranscriptApi(http_client=session)

    # Load captions.json
    data = json.loads(input_path.read_text(encoding="utf-8"))
    skipped = data.get("skipped_videos", [])
    existing_ids = {v["id"] for v in data.get("videos", [])}

    retryable = [v for v in skipped if v["reason"] in RETRYABLE
                 or is_rate_limit_error(Exception(v["reason"]))]

    print(f"Found {len(retryable)} retryable videos (of {len(skipped)} total skipped)")
    print(f"Using cookies: {cookies_path}\n")

    recovered = []
    still_failed = []

    for i, video in enumerate(retryable, 1):
        vid_id = video["id"]
        title = video["title"]
        url = video.get("url", f"https://www.youtube.com/watch?v={vid_id}")

        print(f"[{i}/{len(retryable)}] {title[:60]}")
        text, caption_type = fetch_transcript(api, vid_id, args.lang)

        if text:
            entry = {
                "id": vid_id,
                "title": title,
                "url": url,
                "upload_date": video.get("upload_date", ""),
                "caption_type": caption_type,
                "transcript": text,
            }
            recovered.append(entry)
            data["videos"].append(entry)
            # Remove from skipped
            data["skipped_videos"] = [v for v in data["skipped_videos"] if v["id"] != vid_id]
            print(f"  RECOVERED ({caption_type})")
        else:
            still_failed.append({**video, "reason": caption_type})
            print(f"  STILL FAILED — {caption_type}")

        # Save after each success
        if text:
            data["extracted"] = len(data["videos"])
            data["skipped"] = len(data["skipped_videos"])
            input_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

        if i < len(retryable):
            time.sleep(args.delay)

    print(f"\n{'='*50}")
    print(f"Recovered: {len(recovered)}  |  Still failed: {len(still_failed)}")

    if recovered:
        print(f"\nUpdated {input_path}")
        print("\nNow enrich the recovered videos. Options:")
        print("  A) python export_batches.py --skip-done --size 100")
        print("     (then paste into Claude.ai and import_kb_json.py)")
        print("  B) python build_kb.py --model claude-haiku-4-5")
        print("     (requires ANTHROPIC_API_KEY)")

    if still_failed:
        print(f"\nStill failing ({len(still_failed)}):")
        for v in still_failed:
            print(f"  [{v['reason']}] {v['title'][:55]}")


if __name__ == "__main__":
    main()
