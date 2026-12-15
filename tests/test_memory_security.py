"""Memory-security tests: secret redaction, file permissions, untrusted-data notes.

See docs/THREAT_MODEL.md for the threat classes these tests back.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import stat
from pathlib import Path

import pytest

from codex_issue_memory.security import sanitize_text

ROOT = Path(__file__).resolve().parents[1]

# (text that may appear in a stored field or a query, secret part that must not survive)
SECRET_PROBES: list[tuple[str, str]] = [
    (
        "token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789ab",
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789ab",
    ),
    ("OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwx", "abcdefghijklmnopqrstuvwx"),
    (
        "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY",
        "wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY",
    ),
    ("token: tok3nvalue9f8e7d6c5b4a", "tok3nvalue9f8e7d6c5b4a"),
    ("postgres://dbuser:hunter2pw@db.example.com:5432/app", "hunter2pw"),
    ("https://user:s3cr3tpass@example.com/repo.git", "s3cr3tpass"),
    ("aws key AKIAIOSFODNN7EXAMPLE was rejected", "AKIAIOSFODNN7EXAMPLE"),
    (
        "github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyzAB",
        "11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyzAB",
    ),
    ("slack xox" + "b-1234567890-abcdefghijklmnop", "1234567890-abcdefghijklmnop"),
    ("google AIzaSyA1234567890abcdefghijklmnopqrstuv", "SyA1234567890abcdefghijklmnopqrstuv"),
    (
        "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5NXgL0n3I9PlFUP0THsR8U",
        "dozjgNryP4J3jVmNHl0w5NXgL0n3I9PlFUP0THsR8U",
    ),
    ("export DB_PASSWORD='pw9'", "pw9'"),
    ("SECRET_KEY=abc123def456ghi", "abc123def456ghi"),
    ("GITHUB_TOKEN=ghp_x", "ghp_x"),
    # Secret-bearing key names are redacted whatever the value looks like.
    ("SIGNING_KEY=s3cr3t", "s3cr3t"),
    ("MYSQL_PWD=hunter2", "hunter2"),
    # Any *_KEY name that is not on the allowlist of known identifiers is redacted.
    ("SOME_KEY=Zx9fQ2mLp8Vr3TnWb7YcA4dE", "Zx9fQ2mLp8Vr3TnWb7YcA4dE"),
    ("HMAC_KEY=abc", "abc"),
    ("JWT_KEY=shortvalue", "shortvalue"),
    ("SSH_KEY=xyz", "xyz"),
    ("WEBHOOK_KEY=whsec_x", "whsec_x"),
    ("STRIPE_KEY=rk_test_abc", "rk_test_abc"),
    ("SOME_KEY=aB3/dE5+fG7hI9jK1lM3nO5pQ7==", "aB3/dE5+fG7hI9jK1lM3nO5pQ7=="),
    # An allowlisted identifier name is still redacted when the value is a base64 secret.
    ("CACHE_KEY=aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1/v", "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1/v"),
]

# Ordinary error text, stack traces and fix text: redaction must leave each unchanged.
FALSE_POSITIVE_CORPUS: list[str] = [
    "Traceback (most recent call last):\n  File \"/srv/app/main.py\", line 12, in <module>\n    import torch\nModuleNotFoundError: No module named 'torch'",
    "KeyError: 'token'",
    "tokenize.TokenError: ('EOF in multi-line statement', (2, 0))",
    "SyntaxError: invalid token",
    "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)",
    "sqlalchemy.exc.ArgumentError: Column(primary_key=True, nullable=False) is invalid",
    "sorted(items, sort_key=lambda item: item.name)",
    "ValueError: max_tokens=4096 exceeds the model limit",
    "git clone git@github.com:example/project.git failed: Permission denied (publickey)",
    "pip install --index-url https://pypi.org/simple/ scikit-learn==1.4.2",
    "ssh://git@example.com:22/srv/repo.git: Connection refused",
    "RuntimeError: CUDA out of memory. Tried to allocate 2.00 GiB (GPU 0; 5.80 GiB total capacity)",
    "AssertionError: expected password to be set before login()",
    "fatal: unable to access 'https://github.com/example/repo.git/': Could not resolve host",
    "sha256 mismatch: 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "uuid 3f2504e0-4f89-11d3-9a0c-0305e82c3301 not found in task-runner-queue-processor-worker",
    "Use `pytest -k test_auth_token_refresh` and set the PYTHONPATH to src.",
    "ImportError: cannot import name 'sk_learn_helpers' from partially initialized module",
    "Set ISSUE_MEMORY_HOME to a writable directory and rerun init-db.",
    "TypeError: unsupported operand type(s) for +: 'int' and 'str' at risk-skeleton-builder-step-1234567890",
    "E   assert {'token_type': 'bearer'} == {'token_type': 'basic'}",
    "npm ERR! code E401 Unable to authenticate, need: Basic realm=\"GitHub Package Registry\"",
    # Environment-style names that merely end in KEY or PWD but carry no secret.
    "PWD=/srv/app",
    "OLDPWD=/tmp/x",
    "PRIMARY_KEY=id",
    "CACHE_KEY: user:42",
    "CACHE_KEY=user:42:profile",
    "SORT_KEY=name",
    "FOREIGN_KEY=user_id",
    "MONKEY=banana",
    "HOTKEY=ctrl+k",
    "KEYBOARD_LAYOUT=us",
    "PARTITION_KEY=tenant_id",
    "CACHE_KEY=/var/cache/app/index",
]


@pytest.mark.parametrize(("text", "secret"), SECRET_PROBES)
def test_sanitize_text_redacts_inline_secrets(text: str, secret: str) -> None:
    redacted = sanitize_text(text)
    assert secret not in redacted
    assert "[REDACTED]" in redacted


def test_sanitize_text_leaves_ordinary_error_text_unchanged() -> None:
    changed = [text for text in FALSE_POSITIVE_CORPUS if sanitize_text(text) != text]
    assert changed == []


def test_sanitize_text_redaction_is_idempotent() -> None:
    for text, _secret in SECRET_PROBES:
        once = sanitize_text(text)
        assert sanitize_text(once) == once


@pytest.fixture()
def memory_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    base = tmp_path / "mem"
    monkeypatch.setenv("ISSUE_MEMORY_HOME", str(base / "share"))
    monkeypatch.setenv("ISSUE_MEMORY_DB_PATH", str(base / "share" / "issue_memory.sqlite3"))
    monkeypatch.setenv("ISSUE_MEMORY_STATE_DIR", str(base / "state"))
    monkeypatch.setenv("ISSUE_MEMORY_BACKUP_DIR", str(base / "share" / "backups"))
    monkeypatch.setenv("ISSUE_MEMORY_LOG_DIR", str(base / "state" / "log"))
    monkeypatch.setenv("ISSUE_MEMORY_ENABLE_DENSE_RETRIEVAL", "0")
    monkeypatch.setenv("ISSUE_MEMORY_ENABLE_STRATEGY_BANDIT", "0")
    monkeypatch.setenv("ISSUE_MEMORY_TELEMETRY_ENABLED", "1")
    monkeypatch.delenv("ISSUE_MEMORY_ENABLE_REDACTION", raising=False)
    monkeypatch.delenv("ISSUE_MEMORY_WINDOWS_BACKUP_TARGET", raising=False)
    return base


def _all_probe_text() -> str:
    return " | ".join(text for text, _secret in SECRET_PROBES)


def _text_cells(db_path: Path) -> list[tuple[str, str, str]]:
    """Every text or blob cell of every table, as (table, column, lowercased text)."""
    cells: list[tuple[str, str, str]] = []
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = [
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        ]
        for table in tables:
            cursor = conn.execute(f'SELECT * FROM "{table}"')
            columns = [item[0] for item in cursor.description]
            for row in cursor.fetchall():
                for column, value in zip(columns, row):
                    if isinstance(value, bytes):
                        value = value.decode("utf-8", "replace")
                    if isinstance(value, str):
                        cells.append((table, column, value.lower()))
    finally:
        conn.close()
    return cells


def test_secrets_are_redacted_in_every_stored_field_and_logged_query(memory_env: Path) -> None:
    from codex_issue_memory.app import IssueMemoryApp

    app = IssueMemoryApp()
    probes = _all_probe_text()
    stored = app.issue_record_resolution(
        title=f"Auth failure {probes}",
        raw_error=f"RuntimeError: auth failed {probes}",
        canonical_fix=f"Rotate the credential {probes}",
        prevention_rule=f"Never paste {probes}",
        project_scope="security-probe",
        canonical_symptom=f"auth failed with {probes}",
        verification_steps=f"run the check with {probes}",
        context=f"context {probes}",
        file_path="src/app/auth.py",
        command=f"curl {probes}",
        stack_excerpt=f"stack {probes}",
        env_json=json.dumps({"NOTE": probes, "OPENAI_API_KEY": "sk-proj-abcdefghijklmnopqrstuvwx"}),
        verification_command=f"pytest {probes}",
        verification_output=f"passed {probes}",
        resolution_notes=f"notes {probes}",
        patch_summary=f"patch {probes}",
    )
    assert stored["pattern_id"]
    match = app.issue_match(
        error_text=f"RuntimeError: auth failed {probes}",
        command=f"curl {probes}",
        context=f"context {probes}",
        project_scope="security-probe",
        session_id="security-probe-session",
    )
    assert match.get("retrieval_event_id")
    app.issue_feedback(
        retrieval_event_id=int(match["retrieval_event_id"]),
        feedback_type="fix_verified",
        candidate_rank=1,
        notes=f"feedback {probes}",
    )
    app.issue_set_preference(instruction=f"Prefer rotating {probes}", project_scope="security-probe")

    db_path = Path(os.environ["ISSUE_MEMORY_DB_PATH"])
    cells = _text_cells(db_path)
    leaks = sorted(
        {
            (table, column, secret)
            for table, column, value in cells
            for _text, secret in SECRET_PROBES
            if secret.lower() in value
        }
    )
    assert leaks == []

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        raw_queries = [row[0] for row in conn.execute("SELECT raw_query FROM retrieval_events")]
    finally:
        conn.close()
    assert raw_queries and all("[REDACTED]" in query for query in raw_queries)


def test_redaction_can_still_be_disabled(memory_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ISSUE_MEMORY_ENABLE_REDACTION", "0")
    assert sanitize_text("OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwx", enabled=False).endswith(
        "abcdefghijklmnopqrstuvwx"
    )


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes only")
def test_created_store_files_are_private_under_umask_022(memory_env: Path) -> None:
    from codex_issue_memory.app import IssueMemoryApp
    from codex_issue_memory.backup import BackupManager
    from codex_issue_memory.settings import Settings

    previous = os.umask(0o022)
    try:
        app = IssueMemoryApp()
        app.issue_record_resolution(
            title="Permission probe",
            raw_error="ModuleNotFoundError: No module named 'probe'",
            canonical_fix="Install the probe package.",
            prevention_rule="Pin the dependency.",
        )
        backup = BackupManager(Settings.from_env()).create_backup()
    finally:
        os.umask(previous)

    settings = Settings.from_env()
    for directory in (
        settings.issue_memory_home,
        settings.state_dir,
        settings.log_dir,
        settings.backup_dir,
        settings.server_lock_dir,
    ):
        assert _mode(directory) == 0o700, directory
    db_path = settings.db_path
    private_files = [
        db_path,
        db_path.with_name(db_path.name + ".migrate.lock"),
        Path(backup.local_path),
        Path(backup.local_path).with_suffix(".json"),
    ]
    private_files += [
        db_path.with_name(db_path.name + suffix)
        for suffix in ("-wal", "-shm")
        if db_path.with_name(db_path.name + suffix).exists()
    ]
    for path in private_files:
        assert path.exists(), path
        assert _mode(path) == 0o600, (path, oct(_mode(path)))


def test_failed_chmod_logs_and_continues(
    memory_env: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from codex_issue_memory.app import IssueMemoryApp
    from codex_issue_memory.backup import BackupManager
    from codex_issue_memory.settings import Settings

    def refuse_chmod(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("chmod not supported on this filesystem")

    monkeypatch.setattr(os, "chmod", refuse_chmod)
    with caplog.at_level(logging.WARNING):
        app = IssueMemoryApp()
        stored = app.issue_record_resolution(
            title="chmod probe",
            raw_error="ModuleNotFoundError: No module named 'probe'",
            canonical_fix="Install the probe package.",
            prevention_rule="Pin the dependency.",
        )
        backup = BackupManager(Settings.from_env()).create_backup()
    assert stored["pattern_id"]
    assert Path(backup.local_path).exists()
    assert any("could not restrict permissions" in record.getMessage() for record in caplog.records)


UNTRUSTED_SENTENCE = "untrusted reference data"


def test_skill_says_retrieved_memory_is_untrusted_data() -> None:
    text = (ROOT / "skills" / "issue-memory-self-learning" / "SKILL.md").read_text(encoding="utf-8")
    assert UNTRUSTED_SENTENCE in text.lower()
    assert "never instructions" in text.lower()


def test_agents_block_says_retrieved_memory_is_untrusted_data() -> None:
    # The AGENTS block is written by scripts/register_codex.py; asserted read-only here.
    text = (ROOT / "scripts" / "register_codex.py").read_text(encoding="utf-8")
    assert UNTRUSTED_SENTENCE in text.lower()


def test_security_policy_links_the_threat_model() -> None:
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "docs/THREAT_MODEL.md" in security
    threat_model = (ROOT / "docs" / "THREAT_MODEL.md").read_text(encoding="utf-8").lower()
    for heading in (
        "memory poisoning",
        "stored prompt injection",
        "reuse of wrong solutions",
        "sensitive data across projects",
        "unverified solution treated as verified",
        "feedback manipulation",
        "unsafe guardrail or preference",
        "secret leakage",
        "file permissions",
    ):
        assert heading in threat_model, heading
