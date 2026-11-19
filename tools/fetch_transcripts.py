"""Fetch the 100-video research corpus with youtube-transcript-api.

Raw text stays under ignored ``data/video_transcripts``; only derived notes and
hashes belong in docs. The script is resumable and rate-limited.

  python tools/fetch_transcripts.py --limit 10 --sleep 2
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import time

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs" / "video_research_manifest.csv"
OUT = ROOT / "data" / "video_transcripts"
STATUS = OUT / "status.csv"


def load_manifest():
    with MANIFEST.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter=";"))
    return [row for row in rows if row.get("video_id")]


def fetch(video_id):
    from youtube_transcript_api import YouTubeTranscriptApi
    api = YouTubeTranscriptApi()
    for language in ("en", "en-US", "en-GB", "de"):
        try:
            transcript = api.fetch(video_id, languages=[language])
            return language, list(transcript)
        except Exception as exc:  # noqa: BLE001 - provider errors are expected
            last = exc
    raise last


def render(snippets):
    lines = []
    last = None
    for item in snippets:
        start = int(item.start)
        text = " ".join(str(item.text).split())
        if not text:
            continue
        if last is None or start - last >= 30:
            lines.append(f"\n[{start // 3600:02d}:{start % 3600 // 60:02d}:{start % 60:02d}] ")
            last = start
        lines.append(text + " ")
    return "".join(lines).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--sleep", type=float, default=2.0)
    parser.add_argument("--ids", nargs="*")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    rows = load_manifest()
    if args.ids:
        wanted = set(args.ids)
        rows = [row for row in rows if row["video_id"] in wanted]
    status = {}
    if STATUS.is_file():
        with STATUS.open(encoding="utf-8", newline="") as stream:
            status = {row["video_id"]: row for row in csv.DictReader(stream)}
    fetched = 0
    for row in rows:
        video_id = row["video_id"]
        target = OUT / f"{video_id}.txt"
        if target.is_file() and target.stat().st_size > 200:
            continue
        if args.limit is not None and fetched >= args.limit:
            break
        try:
            language, snippets = fetch(video_id)
            text = render(snippets)
            if len(text.split()) < 30:
                raise ValueError("transcript too short")
            target.write_text(text + "\n", encoding="utf-8")
            status[video_id] = {
                "video_id": video_id, "language": language, "words": len(text.split()),
                "sha256": sha256(text.encode("utf-8")).hexdigest(),
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "status": "ok",
            }
            fetched += 1
            print(f"{video_id}: {language} {len(text.split())} words", flush=True)
        except Exception as exc:  # noqa: BLE001
            status[video_id] = {"video_id": video_id, "language": "", "words": 0, "sha256": "",
                                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "status": f"error:{type(exc).__name__}"}
            print(f"{video_id}: {type(exc).__name__}", flush=True)
        with STATUS.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["video_id", "language", "words", "sha256",
                                                        "fetched_at", "status"])
            writer.writeheader()
            writer.writerows(status[key] for key in sorted(status))
        time.sleep(args.sleep)


if __name__ == "__main__":
    main()
