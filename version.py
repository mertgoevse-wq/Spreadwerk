"""Single source of truth for the product version.

Every place that shows a version (health endpoint, dashboard footer, release
scripts) imports this module.  There is exactly one line to change for a
release.
"""
from __future__ import annotations

__version__ = "1.0.0"
RELEASE_NAME = "Spreadwerk Paper"
RELEASE_DATE = "2026-12-12"
PRODUCT_LINE = "Lokales Papier-Trading mit Prüfprotokoll"


def version_info() -> dict:
    """Return the version block that ``/api/health`` publishes."""
    return {
        "version": __version__,
        "name": RELEASE_NAME,
        "released": RELEASE_DATE,
        "product": PRODUCT_LINE,
    }
