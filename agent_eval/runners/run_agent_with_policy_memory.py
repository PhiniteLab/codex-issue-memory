#!/usr/bin/env python3
"""CLI entrypoint for the policy-memory offline agent dry-run."""

from __future__ import annotations

import sys
from pathlib import Path
from collections.abc import Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_eval.runners.common import run_cli  # noqa: E402


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli("policy_memory", argv)


if __name__ == "__main__":
    raise SystemExit(main())
