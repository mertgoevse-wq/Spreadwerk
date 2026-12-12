"""Command line for the one pre-registered micro policy."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from preregistration import main  # noqa: E402

if __name__ == "__main__":
    main()
