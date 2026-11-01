"""ffproj: automatic fantasy football projections, variance and matchup odds."""

from pathlib import Path as _Path

# Single source of truth: the VERSION file at the repo root (semantic versioning, alpha pre-releases).
__version__ = (_Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()
