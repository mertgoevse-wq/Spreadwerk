import json
import struct
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]


class DesktopIconTests(TestCase):
    def test_icon_files_and_manifest_are_present(self):
        ico = (ROOT / "static" / "icon.ico").read_bytes()
        reserved, kind, count = struct.unpack("<HHH", ico[:6])
        self.assertEqual((reserved, kind), (0, 1))
        self.assertGreaterEqual(count, 7)
        self.assertIn(b"\x89PNG\r\n\x1a\n", ico[:200])
        for name in ("icon.svg", "icon-16.png", "icon-32.png", "icon-256.png", "icon-512.png"):
            self.assertTrue((ROOT / "static" / name).is_file(), name)
        manifest = json.loads((ROOT / "static" / "manifest.webmanifest").read_text(encoding="utf-8"))
        sources = [item["src"] for item in manifest["icons"]]
        self.assertIn("/icon-256.png", sources)
        self.assertIn("/icon.svg", sources)

    def test_dashboard_contains_autopilot_terminal(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        for token in ("Training starten", "autopilot-meter", "activity-log",
                      "Spielgeld", "Bester Research-Kandidat · nicht freigegeben"):
            self.assertIn(token, html)
