"""Fetch YouTube subtitles with yt-dlp when the transcript API is blocked.

The transcript API hits ``IpBlocked``/HTTP 429; yt-dlp uses a different request
path and writes subtitle files directly. Raw text stays under the ignored
``data/video_transcripts`` folder.

  python tools/transcript_fallback.py --ids dQw4w9WgXcQ --sleep 5
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "video_transcripts"


def executable():
    found = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
    if found:
        return found
    return None


def fetch(video_id, *, languages="en,de", sleep=5.0, timeout=180):
    exe = executable()
    if exe is None:
        raise RuntimeError("yt-dlp ist nicht installiert.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id or ""):
        raise ValueError("Ungültige Video-ID.")
    target = OUT / video_id
    target.mkdir(parents=True, exist_ok=True)
    command = [
        exe, "--skip-download", "--write-auto-subs", "--write-subs",
        "--sub-langs", languages, "--sub-format", "vtt",
        "--sleep-subtitles", str(max(0.0, sleep)),
        "--no-warnings", "--no-playlist",
        "-o", str(target / "%(id)s.%(ext)s"),
        f"https://www.youtube.com/watch?v={video_id}",
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=timeout,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError("yt-dlp hat das Zeitlimit überschritten.") from None
    files = sorted(target.glob("*.vtt"))
    if not files:
        message = (completed.stderr or completed.stdout or "").strip().splitlines()
        raise RuntimeError(message[-1][:200] if message else "Keine Untertitel gefunden.")
    text = clean_vtt(files[0].read_text(encoding="utf-8", errors="replace"))
    (target / f"{video_id}.txt").write_text(text, encoding="utf-8")
    words = len(text.split())
    return {"video_id": video_id, "file": str(files[0]), "words": words,
            "selected": files[0].suffix, "sources": [f.name for f in files]}


def clean_vtt(raw):
    lines, seen = [], set()
    for line in raw.splitlines():
        if line.startswith(("WEBVTT", "Kind:", "Language:")) or "-->" in line or not line.strip():
            continue
        text = re.sub(r"<[^>]+>", "", line).strip()
        if text and text not in seen:
            seen.add(text)
            lines.append(text)
    return " ".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", nargs="+", required=True)
    parser.add_argument("--languages", default="en,de")
    parser.add_argument("--sleep", type=float, default=5.0)
    args = parser.parse_args()
    results = []
    for video_id in args.ids:
        try:
            results.append(fetch(video_id, languages=args.languages, sleep=args.sleep))
        except (RuntimeError, ValueError) as exc:
            results.append({"video_id": video_id, "error": str(exc)[:300]})
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if any("file" in row for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
