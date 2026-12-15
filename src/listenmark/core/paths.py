"""Where things live on disk, following the XDG base directory spec."""

import os
from pathlib import Path


def _base(variable: str, fallback: str) -> Path:
    value = os.environ.get(variable)
    return (Path(value) if value else Path.home() / fallback) / "listenmark"


def data_dir() -> Path:
    return _base("XDG_DATA_HOME", ".local/share")


def cache_dir() -> Path:
    return _base("XDG_CACHE_HOME", ".cache")


def ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def make_private():
    """Keep other accounts out: feeds of paid shows carry personal addresses."""
    for folder in (data_dir(), cache_dir()):
        ensure(folder).chmod(0o700)
