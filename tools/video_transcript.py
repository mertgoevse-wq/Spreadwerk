"""Turn YouTube VTT captions into a clean, timestamped transcript.

Usage:
  python tools/video_transcript.py data/video_transcripts/ID.en.vtt --out data/video_transcripts/ID.txt
  python tools/video_transcript.py data/video_transcripts/ID.en.vtt --chapter 57:42 1:10:53
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re


_TAG = re.compile(r"<[^>]+>")
_STAMP = re.compile(r"^(\d{2}):(\d{2}):(\d{2})\.(\d{3})\s+-->")


def _seconds(value):
    parts = value.split(":")
    if len(parts) == 2:
        minutes, seconds = parts
        return int(minutes) * 60 + float(seconds)
    hours, minutes, seconds = parts
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _clock(seconds):
    seconds = int(seconds)
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def parse_vtt(path):
    """Return [(start_seconds, text)] with rolling caption duplicates removed."""
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    rows = []
    start = None
    current = []
    for line in lines:
        match = _STAMP.match(line.strip())
        if match:
            if start is not None and current:
                text = _TAG.sub("", " ".join(current))
                text = " ".join(text.split())
                if text:
                    rows.append((start, text))
            start = int(match.group(1)) * 3600 + int(match.group(2)) * 60 + int(match.group(3)) + int(match.group(4)) / 1000
            current = []
        elif start is not None and line.strip() and not line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")):
            current.append(line)
    if start is not None and current:
        text = _TAG.sub("", " ".join(current))
        text = " ".join(text.split())
        if text:
            rows.append((start, text))
    cleaned = []
    last = ""
    for start, text in rows:
        signature = text.casefold()
        if signature == last or signature in last:
            continue
        if last and last in signature:
            cleaned.pop()
        cleaned.append((start, text))
        last = signature
    return cleaned


def render(rows, start=None, end=None):
    kept = [(stamp, text) for stamp, text in rows if (start is None or stamp >= start) and (end is None or stamp < end)]
    out = []
    last_stamp = None
    for stamp, text in kept:
        # One timestamp per 30 seconds keeps the text readable for long videos.
        if last_stamp is None or stamp - last_stamp >= 30:
            out.append(f"\n[{_clock(stamp)}] ")
            last_stamp = stamp
        out.append(text + " ")
    return "".join(out).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vtt", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--chapter", nargs=2, metavar=("START", "END"))
    parser.add_argument("--stats", action="store_true")
    args = parser.parse_args()
    rows = parse_vtt(args.vtt)
    if args.stats or not (args.out or args.chapter):
        words = sum(len(text.split()) for _, text in rows)
        print(f"rows={len(rows)} words={words} span={_clock(rows[-1][0]) if rows else '00:00:00'}")
        if not (args.out or args.chapter):
            return
    start = end = None
    if args.chapter:
        start, end = (_seconds(value) for value in args.chapter)
    text = render(rows, start, end)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.out} ({len(text)} chars)")
    else:
        print(text)


if __name__ == "__main__":
    main()
