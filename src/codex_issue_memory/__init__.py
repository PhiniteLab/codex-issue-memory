"""codex_issue_memory package."""

import sys
from importlib import metadata as _metadata
from pathlib import Path as _Path

from . import (
    backup,
    learning,
    matching,
    migrations,
    models,
    normalization,
    retrieval,
    services,
    settings,
    storage,
)


def _read_version() -> str:
    """Return the version declared in ``pyproject.toml``, the single authority.

    An installed package reports it through its metadata. A plain source tree on
    ``PYTHONPATH`` (no installation) reads the checkout's ``pyproject.toml``.
    """
    try:
        return _metadata.version("codex-issue-memory")
    except _metadata.PackageNotFoundError:
        pass
    try:
        if sys.version_info >= (3, 11):
            import tomllib
        else:
            import tomli as tomllib  # pyright: ignore[reportMissingImports]
        pyproject = _Path(__file__).resolve().parents[2] / "pyproject.toml"
        return str(tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"])
    except (ImportError, OSError, KeyError, ValueError):
        return "0+unknown"


__version__ = _read_version()

__all__ = [
    "settings",
    "models",
    "normalization",
    "retrieval",
    "storage",
    "matching",
    "migrations",
    "backup",
    "services",
    "learning",
    "__version__",
]
