"""Offline deterministic agent dry-run harness.

This package is intentionally separate from the runtime ``codex_issue_memory``
package root. It provides proxy-only local evaluation utilities and never calls
LLMs or the network.
"""

from __future__ import annotations

from codex_issue_memory import __version__

__all__ = ["__version__"]
