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
    # Split so the source text is not itself a token-shaped string.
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


# Further secret formats. Kept apart from
# SECRET_PROBES because a truncated key block is redacted to the end of the text
# and would hide the probes joined after it in the store-level test.
EXTRA_SECRET_PROBES: list[tuple[str, str]] = [
    # Secret names in any case, glued names, YAML keys.
    ("connect failed: db_password=Hunter2Canary01", "Hunter2Canary01"),
    ("Db_Password=Hunter2Canary02 rejected", "Hunter2Canary02"),
    ("openai_api_key=lowerKey12345", "lowerKey12345"),
    (
        "[default]\naws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYCANARY05",
        "wJalrXUtnFEMI/K7MDENG/bPxRfiCYCANARY05",
    ),
    ("aws_session_token=FwoGZXIvYXdzEJrSessionCanary", "FwoGZXIvYXdzEJrSessionCanary"),
    ("database:\n  db_password: YamlCanary19", "YamlCanary19"),
    ("jwt_secret = 'JwtCanary03value'", "JwtCanary03value"),
    ("hmac_key=HmacCanary04value", "HmacCanary04value"),
    ("secret_key = 'django-insecure-DjCanary36'", "DjCanary36"),
    ("PGPASSWORD=PgCanary08 psql -h db -U app", "PgCanary08"),
    ("const cfg = {clientSecret: 'CamelCanary41x'}", "CamelCanary41x"),
    ("TOKEN=abc", "abc"),
    # Quoted keys (JSON, Python dict reprs).
    ('request body {"password": "JsonCanary15pw"} rejected', "JsonCanary15pw"),
    ('{"OPENAI_API_KEY": "JsonCanary16abc"}', "JsonCanary16abc"),
    ('{"api_key":"JsonCanary17xyz"}', "JsonCanary17xyz"),
    ("settings={'password': 'ReprCanary18', 'user': 'app'}", "ReprCanary18"),
    ('{"token": "abc123def456ghi789"}', "abc123def456ghi789"),
    ('{\\"password\\": \\"EscapedCanary42\\"}', "EscapedCanary42"),
    # The scheme and the credential of an Authorization header.
    (
        "curl -H 'Authorization: Basic Q2FuYXJ5MTA6aHVudGVyMnB3ZA==' https://api.example.com",
        "Q2FuYXJ5MTA6aHVudGVyMnB3ZA==",
    ),
    ("authorization: token GhCanary11opaquevalue", "GhCanary11opaquevalue"),
    ("Proxy-Authorization: Custom CustomCanary43", "CustomCanary43"),
    ('Authorization: Digest username="bob", response="DigestCanary44"', "DigestCanary44"),
    ("Authorization: OpaqueCanary45", "OpaqueCanary45"),
    ("bearer Zx9OpaqueBearer0123", "Zx9OpaqueBearer0123"),
    # PGP key blocks and key blocks with no END line (fail closed to the end).
    (
        "-----BEGIN PGP PRIVATE KEY BLOCK-----\n\nlQOYBGCanaryPgp21xyz\n-----END PGP PRIVATE KEY BLOCK-----",
        "lQOYBGCanaryPgp21xyz",
    ),
    (
        "ssh: could not parse key file: -----BEGIN OPENSSH PRIVATE KEY-----\n"
        "b3BlbnNzaC1rZXktdjEAPEMCANARY13zz\nAAAAMwAAAAtzc2gtZWQyNTUxOQAAACBb",
        "AAAAMwAAAAtzc2gtZWQyNTUxOQAAACBb",
    ),
    # URL userinfo with no colon, raw "@" or "/" in the password.
    ("git clone https://TokCanary32opaque9@github.com/org/repo.git", "TokCanary32opaque9"),
    ("postgres://app:p@ssUrlCanary33@db.internal:5432/app", "ssUrlCanary33"),
    ("https://user:pa/ssUrlCanary9@host.example/x", "ssUrlCanary9"),
    # Quoted values with spaces, values cut at "," or ";".
    ('DB_PASSWORD="correct horse QuoteCanary29 staple"', "horse QuoteCanary29 staple"),
    ('DB_PASSWORD="unterminated TailCanary46', "TailCanary46"),
    ("DB_PASSWORD=abc,CommaCanary30", "CommaCanary30"),
    ("API_TOKEN=ab;SemiCanary31", "SemiCanary31"),
    # A second URL inside the same run (a query parameter, a comma-separated list).
    ("https://proxy.example/fetch?url=https://user:Pw9secretQ@host/x", "Pw9secretQ"),
    ("--find-links=https://pypi.org/simple,https://user:Pw9secretL@private/simple", "Pw9secretL"),
    # A key as a path segment is redacted unless the segment is lowercase words.
    ("/v1/keys/sk-proj-Ab3dE5fG7hI9jK1lM3nO5p/revoke", "Ab3dE5fG7hI9jK1lM3nO5p"),
    # Thresholds of the "looks like a secret" test for allowlisted *_KEY names
    # (validation mutants SE3, SE6): 24+ characters, two character classes.
    ("CACHE_KEY=abcdefghijklmnopqrstuvwx1234", "abcdefghijklmnopqrstuvwx1234"),
    ("CACHE_KEY=abcdefghijklmnopqrstuv12", "abcdefghijklmnopqrstuv12"),
]

# Ordinary text that one of the newer rules could hit; each must stay unchanged.
NEWER_RULE_FALSE_POSITIVES: list[str] = [
    "HTTPError: 401 Unauthorized: missing bearer token in request",
    "ValueError: invalid password: too short (minimum 12 characters)",
    "requests.Request(headers={'Accept': 'json'}, authorization=None)",
    "authorization: failed for user bob",
    "sqlite3.IntegrityError while executing: UPDATE users SET password = ? WHERE id = ?",
    "UPDATE users SET password=:password WHERE id=:id",
    "cursor.execute('UPDATE users SET password = %s WHERE id = %s', (new, uid))",
    "api_key=None",
    "verify_token=False",
    "if password == expected: return True",
    "password_required: true",
    "max_tokens: 512",
    "/srv/models/sk-classifier-production-weights/v2.pt",
    "def connect(db_password: str, api_key: str | None = None) -> None:",
    "def login(token: Optional[str] = None, secret: SecretStr = SECRET) -> bool:",
    "interface Config { password: string; apiKey: string }",
    "http://localhost:8080/pkg@1.2.3",
    "pip install git+https://github.com/org/repo.git@v1.2.3",
    "https://registry.npmjs.org/@scope/pkg",
    "https://www.npmjs.com/package/@types/node",
    "ssh://deploy-bot@git.example.com/srv/repo.git",
    "token: expected",
    "token=abcdefghij1",
    "DB_PASSWORD=[REDACTED]",
    "Authorization: [REDACTED]",
    # Allowlisted *_KEY values below the secret-like thresholds (SE3, SE4, SE6).
    "CACHE_KEY=abcdefghijklmnopqrstu12",
    "CACHE_KEY=abcdefghijklmnopqrstuvwxyzab",
    "CACHE_KEY=/var/cache/app/v2/index0001.bin",
]


@pytest.mark.parametrize(("text", "secret"), EXTRA_SECRET_PROBES)
def test_extra_secret_formats_are_redacted(text: str, secret: str) -> None:
    redacted = sanitize_text(text)
    assert secret not in redacted
    assert "[REDACTED" in redacted
    assert sanitize_text(redacted) == redacted


@pytest.mark.parametrize("text", NEWER_RULE_FALSE_POSITIVES)
def test_newer_rule_ordinary_text_is_unchanged(text: str) -> None:
    assert sanitize_text(text) == text


def test_authorization_scheme_is_redacted_with_the_credential() -> None:
    redacted = sanitize_text("Authorization: Basic Q2FuYXJ5MTA6aHVudGVyMnB3ZA==")
    assert redacted == "Authorization: [REDACTED]"


def test_truncated_key_block_is_redacted_to_the_end_of_the_text() -> None:
    redacted = sanitize_text("before -----BEGIN RSA PRIVATE KEY-----\nMIIEabc\nmore")
    assert redacted == "before [REDACTED_PRIVATE_KEY]"


def test_json_keys_use_the_free_text_name_rule() -> None:
    from codex_issue_memory.security import sanitize_json_text

    secret = {"HMAC_KEY": "Rr2hmacvalue0001", "DB_PWD": "Rr1hunter2", "PGPASSWORD": "Rr1pgpw"}
    redacted = json.loads(sanitize_json_text(json.dumps(secret)))
    assert redacted == {key: "[REDACTED]" for key in secret}
    kept = {"PRIMARY_KEY": "id", "SORT_KEY": "name", "PWD": "/srv/app"}
    assert json.loads(sanitize_json_text(json.dumps(kept))) == kept


def test_json_identifiers_are_kept_and_opaque_values_are_not() -> None:
    from codex_issue_memory.security import sanitize_json_text

    kept = {
        "CONDA_DEFAULT_ENV": "research_environment_2024",
        "GIT_COMMIT": "385d202abcdef0123456789abcdef0123456789a",
        "QUEUE": "task-runner-queue-processor-worker",
        # A 20-letter English word is a readable word (word bound 22 letters).
        "FEATURE_FLAG": "internationalization_enabled",
    }
    assert json.loads(sanitize_json_text(json.dumps(kept))) == kept
    opaque = {
        "NOTE": "aB3dE5fG7hI9jK1lM3nO5pQ7",
        "BUILD_ID": "385d202abcdef0123456789abcdef0123456789a",
        "LABEL": "k9x2m4p7q1w8e3r6t5y0u2i4o",
        # A lowercase token with separators and long runs is not a readable identifier.
        "NOTE_B": "tkn-123456789012-zxcvbnmasdfghjklqw",
        "NOTE_C": "abcdefghijklmnopqrstuvwx-qwertyuiopasdf",
    }
    assert json.loads(sanitize_json_text(json.dumps(opaque))) == {
        key: "[REDACTED]" for key in opaque
    }
