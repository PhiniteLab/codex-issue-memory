"""Test-suite guard: no test may point CODEX_HOME at the real ~/.codex."""

from __future__ import annotations

import os
from pathlib import Path
import pwd

import pytest


def _real_codex_home() -> Path:
    # The account's home from the password database, so a test that rewrites HOME
    # cannot hide the real directory from the check.
    return Path(pwd.getpwuid(os.getuid()).pw_dir, ".codex").resolve()


def _fail_if_real_codex_home() -> None:
    value = os.environ.get("CODEX_HOME")
    if value and Path(value).expanduser().resolve() == _real_codex_home():
        pytest.fail(
            "CODEX_HOME points at the real ~/.codex; tests must use a scratch directory",
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _never_use_the_real_codex_home():
    _fail_if_real_codex_home()
    yield
    _fail_if_real_codex_home()
