"""Generate the Spreadwerk SVG, PNG and Windows ICO without dependencies."""
from __future__ import annotations

import math
from pathlib import Path
import struct
import zlib

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
SIZE = 1024  # supersampled canvas


def _blend(buffer, x, y, color, alpha=1.0):
    if not (0 <= x < SIZE and 0 <= y < SIZE) or alpha <= 0:
        return
    index = (y * SIZE + x) * 4
    r, g, b = color
    a = max(0.0, min(1.0, alpha))
    old_a = buffer[index + 3] / 255
    new_a = a + old_a * (1 - a)
    if new_a <= 0:
        return
    for offset, value in enumerate((r, g, b)):
        buffer[index + offset] = int(
            (value * a + buffer[index + offset] * old_a * (1 - a)) / new_a
        )
    buffer[index + 3] = int(new_a * 255)


def _rounded_rect(buffer, x0, y0, x1, y1, radius, color, alpha=1.0):
    for y in range(max(0, int(y0)), min(SIZE, int(y1))):
        for x in range(max(0, int(x0)), min(SIZE, int(x1))):
            dx = max(x0 + radius - x, 0, x - (x1 - radius))
            dy = max(y0 + radius - y, 0, y - (y1 - radius))
            if dx * dx + dy * dy <= radius * radius:
                _blend(buffer, x, y, color, alpha)


def _segment(buffer, x0, y0, x1, y1, width, color, alpha=1.0):
    half = width / 2
    min_x, max_x = int(min(x0, x1) - half - 2), int(max(x0, x1) + half + 2)
    min_y, max_y = int(min(y0, y1) - half - 2), int(max(y0, y1) + half + 2)
    dx, dy = x1 - x0, y1 - y0
    length = dx * dx + dy * dy
    for y in range(max(0, min_y), min(SIZE, max_y)):
        for x in range(max(0, min_x), min(SIZE, max_x)):
            t = 0 if length == 0 else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / length))
            px, py = x0 + t * dx, y0 + t * dy
            distance = math.hypot(x - px, y - py)
            if distance <= half:
                _blend(buffer, x, y, color, alpha)


def _dot(buffer, cx, cy, radius, color):
    for y in range(int(cy - radius - 2), int(cy + radius + 2)):
        for x in range(int(cx - radius - 2), int(cx + radius + 2)):
            distance = math.hypot(x - cx, y - cy)
            if distance <= radius:
                _blend(buffer, x, y, color, 1.0)


def draw():
    scale = SIZE / 256
    buffer = bytearray(SIZE * SIZE * 4)
    _rounded_rect(buffer, 0, 0, SIZE - 1, SIZE - 1, 58 * scale, (10, 18, 25), 1.0)
    _rounded_rect(buffer, 7 * scale, 7 * scale, SIZE - 7 * scale, SIZE - 7 * scale,
                  52 * scale, (16, 30, 39), 1.0)
    # Subtle grid.
    for value in range(48, 256, 52):
        _segment(buffer, value * scale, 38 * scale, value * scale, 218 * scale,
                 0.7 * scale, (35, 64, 72), 0.35)
    for value in range(52, 230, 44):
        _segment(buffer, 34 * scale, value * scale, 222 * scale, value * scale,
                 0.7 * scale, (35, 64, 72), 0.28)
    # Spread gap.
    _segment(buffer, 128 * scale, 40 * scale, 128 * scale, 216 * scale,
             2.2 * scale, (58, 104, 116), 0.45)
    # Left (turquoise) and right (blue) price paths.
    _segment(buffer, 44 * scale, 82 * scale, 88 * scale, 116 * scale, 12 * scale, (111, 242, 208))
    _segment(buffer, 88 * scale, 116 * scale, 118 * scale, 152 * scale, 12 * scale, (111, 242, 208))
    _segment(buffer, 138 * scale, 166 * scale, 170 * scale, 122 * scale, 12 * scale, (106, 168, 255))
    _segment(buffer, 170 * scale, 122 * scale, 212 * scale, 74 * scale, 12 * scale, (106, 168, 255))
    # Endpoints.
    _dot(buffer, 44 * scale, 82 * scale, 7 * scale, (170, 255, 232))
    _dot(buffer, 212 * scale, 74 * scale, 7 * scale, (170, 205, 255))
    # Baseline.
    _segment(buffer, 40 * scale, 214 * scale, 216 * scale, 214 * scale,
             2.5 * scale, (111, 242, 208), 0.55)
    return buffer


def downsample(buffer, target):
    scale = SIZE // target
    pixels = bytearray(target * target * 4)
    for y in range(target):
        for x in range(target):
            totals = [0, 0, 0, 0]
            for dy in range(scale):
                for dx in range(scale):
                    index = ((y * scale + dy) * SIZE + (x * scale + dx)) * 4
                    for channel in range(4):
                        totals[channel] += buffer[index + channel]
            count = scale * scale
            index = (y * target + x) * 4
            for channel in range(4):
                pixels[index + channel] = totals[channel] // count
    return bytes(pixels)


def png(width, height, pixels):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    raw = b"".join(b"\x00" + pixels[row * width * 4:(row + 1) * width * 4]
                   for row in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def write_ico(images, path):
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries, payload = b"", b""
    for size, data in images:
        entries += struct.pack("<BBBBHHII", 0 if size >= 256 else size,
                               0 if size >= 256 else size, 0, 0, 1, 32, len(data), offset)
        payload += data
        offset += len(data)
    path.write_bytes(header + entries + payload)


def main():
    STATIC.mkdir(exist_ok=True)
    buffer = draw()
    sizes = (256, 192, 180, 128, 64, 48, 32, 24, 16)
    images = []
    for size in sizes:
        pixels = downsample(buffer, size)
        data = png(size, size, pixels)
        images.append((size, data))
        (STATIC / f"icon-{size}.png").write_bytes(data)
    for size in (512,):
        pixels = downsample(buffer, size)
        (STATIC / "icon-512.png").write_bytes(png(size, size, pixels))
    write_ico(images, STATIC / "icon.ico")
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-label="Spreadwerk">
  <rect width="64" height="64" rx="15" fill="#0a1219"/>
  <rect x="2" y="2" width="60" height="60" rx="13" fill="#101e27"/>
  <g stroke="#233f48" stroke-width="0.5" opacity="0.5">
    <path d="M14 10v44M26 10v44M38 10v44M50 10v44M10 18h44M10 30h44M10 42h44M10 54h44"/>
  </g>
  <path d="M32 10v44" stroke="#3a6874" stroke-width="0.7" opacity="0.55"/>
  <path d="M11 21l11 9 8 9" fill="none" stroke="#6ff2d0" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M35 42l8-11 11-12" fill="none" stroke="#6aa8ff" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="11" cy="21" r="2.3" fill="#aaffec"/>
  <circle cx="54" cy="19" r="2.3" fill="#aacdff"/>
  <path d="M10 54h44" stroke="#6ff2d0" stroke-width="1" opacity="0.6"/>
</svg>
"""
    (STATIC / "icon.svg").write_text(svg, encoding="utf-8")
    print(f"icon: {STATIC / 'icon.ico'} ({sum(s for s, _ in images)} bytes images)")


if __name__ == "__main__":
    main()
