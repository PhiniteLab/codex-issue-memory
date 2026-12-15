"""Secret formats that redaction must cover, and ordinary text it must keep.

Each input is a form that once leaked or was over-redacted. Every canary is
fabricated. The rules these rows back are listed in docs/THREAT_MODEL.md,
section 1.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest

from codex_issue_memory.app import IssueMemoryApp
from codex_issue_memory.normalization import make_env_fingerprint
from codex_issue_memory.security import sanitize_json_text, sanitize_text

C = "QzxCanary7Secret"
G = "ghp_Qzx" + "a" * 33
AK = "AKIA" + "Z" * 16
H40 = "0123456789abcdef0123456789abcdef01234567"
H64 = H40 + "0123456789abcdef01234567"

# (row id, free text with the canary C, expected redacted text or None to check only the canary)
TEXT_ROWS: list[tuple[str, str, str | None]] = [
    # A URL whose user part is a vendor token; its password is redacted too.
    ("U1", f"s3n://{AK}:{C}/x+y@my-bucket/data.csv", "s3n://[REDACTED]:[REDACTED]@my-bucket/data.csv"),
    ("U2", f"s3a://{AK}:{C}@bucket/path", "s3a://[REDACTED]:[REDACTED]@bucket/path"),
    ("U3", f"https://{G}:{C}@github.com/o/r.git", "https://[REDACTED]:[REDACTED]@github.com/o/r.git"),
    # An auth scheme word after a secret name; the credential goes with it.
    ("A1", f"{{Authorization=Bearer {C}}}", None),
    ("A2", f"HTTP_AUTHORIZATION=Bearer {C}", "HTTP_AUTHORIZATION=[REDACTED]"),
    ("A3", f"ACCESS_TOKEN: Bearer {C}", "ACCESS_TOKEN: [REDACTED]"),
    ("A4", f"api_token=Basic {C}", "api_token=[REDACTED]"),
    ("A5", f"authorization=token {C}", "authorization=[REDACTED]"),
    ("F35", f"HTTP_AUTHORIZATION=Basic {C}", "HTTP_AUTHORIZATION=[REDACTED]"),
    # ``:=``, ``?=`` and ``+=`` are one separator.
    ("S1", f'dbPassword := "{C}"', 'dbPassword := "[REDACTED]"'),
    ("S2", f"DB_PASSWORD := {C}", "DB_PASSWORD := [REDACTED]"),
    ("S3", f"DB_PASSWORD ?= {C}", "DB_PASSWORD ?= [REDACTED]"),
    ("S4", f"DB_PASSWORD += {C}", "DB_PASSWORD += [REDACTED]"),
    # A YAML block scalar; its more-indented lines are the value.
    ("S7", f"db_password: |\n  {C}", "db_password: [REDACTED]"),
    ("S8", f"db_password: >-\n  {C}", "db_password: [REDACTED]"),
    (
        "S7-nested",
        f"config:\n  db_password: |-\n    {C}\n\n    {C}tail\n  user: app",
        "config:\n  db_password: [REDACTED]\n  user: app",
    ),
    ("S8-crlf", f"db_password: >\r\n  {C}\r\n  more\r\nnext: 1", "db_password: [REDACTED]\r\nnext: 1"),
    # A block under a bare ``token`` is redacted too, whatever its length.
    ("S7-token", "token: |\n  short", "token: [REDACTED]"),
]


@pytest.mark.parametrize(("row", "text", "expected"), TEXT_ROWS, ids=[r[0] for r in TEXT_ROWS])
def test_format_free_text_rows_are_redacted(row: str, text: str, expected: str | None) -> None:
    redacted = sanitize_text(text)
    assert C not in redacted, row
    assert "[REDACTED]" in redacted, row
    if expected is not None:
        assert redacted == expected, row
    assert sanitize_text(redacted) == redacted, row


# Ordinary text near the new rules; each must stay unchanged.
ROUND2_ORDINARY_TEXT = [
    "CC ?= gcc",
    "CFLAGS += -O2 -Wall",
    "counter := 0",
    "requests.Request(headers={'Accept': 'json'}, authorization=None)",
    "authorization: failed for user bob",
    "token: |",
    "description: |\n  password: is checked by the server\nnext: 1",
    "echo ok | grep -c password",
    "max_tokens += 128",
    "https://registry.npmjs.org/@scope/pkg",
    "ssh://git@github.com/org/repo.git",
    "s3n://[REDACTED]:[REDACTED]@my-bucket/data.csv",
]


@pytest.mark.parametrize("text", ROUND2_ORDINARY_TEXT)
def test_format_ordinary_text_is_unchanged(text: str) -> None:
    assert sanitize_text(text) == text


def _redact_json(payload: object) -> object:
    return json.loads(sanitize_json_text(json.dumps(payload)))


# A secret used as a JSON key is replaced.
JSON_KEY_ROWS: list[tuple[str, object, object]] = [
    ("J1", {G: "1"}, {"[REDACTED]": "1"}),
    ("J2", {f"DB_PASSWORD={C}": None}, {"[REDACTED]": None}),
    ("J3", {f"https://bob:{C}@proxy": True}, {"[REDACTED]": True}),
    ("J4", {"outer": {G: 1}}, {"outer": {"[REDACTED]": 1}}),
    ("opaque", {"QzxAbCdEfGhIjKlMnOpQrStU": "x"}, {"[REDACTED]": "x"}),
    ("list", [{G: "1"}], [{"[REDACTED]": "1"}]),
]


@pytest.mark.parametrize(("row", "payload", "expected"), JSON_KEY_ROWS, ids=[r[0] for r in JSON_KEY_ROWS])
def test_secret_json_keys_are_replaced(row: str, payload: object, expected: object) -> None:
    text = sanitize_json_text(json.dumps(payload))
    assert "qzx" not in text.lower(), row
    assert json.loads(text) == expected, row
    assert sanitize_json_text(text) == text, row


def test_colliding_secret_keys_are_kept_apart_in_any_input_order() -> None:
    other = "ghp_Qzx" + "b" * 33
    forward = {G: "1", other: "2", "[REDACTED]": "literal", "PATH": "/usr/bin"}
    backward = dict(reversed(list(forward.items())))
    text = sanitize_json_text(json.dumps(forward))
    assert text == sanitize_json_text(json.dumps(backward))
    assert "qzx" not in text.lower()
    redacted = json.loads(text)
    assert len(redacted) == 4
    assert redacted["PATH"] == "/usr/bin"
    assert redacted["[REDACTED]"] == "literal"
    assert sorted(value for key, value in redacted.items() if key not in ("PATH", "[REDACTED]")) == ["1", "2"]
    assert sanitize_json_text(text) == text


def test_ordinary_env_names_keep_their_keys() -> None:
    env = {
        "TF_FORCE_GPU_ALLOW_GROWTH": "true",
        "XLA_PYTHON_CLIENT_PREALLOCATE": "false",
        "NCCL_ASYNC_ERROR_HANDLING": "1",
        "HF_HUB_ENABLE_HF_TRANSFER": "1",
        "CUDA_VISIBLE_DEVICES": "0,1",
        "PATH": "/usr/local/bin:/usr/bin",
        "pythonVersion": "3.12",
        "conda_default_env": "research",
        "password": "Rr1hunter2",
        "DB_PASSWORD": "Rr1hunter2",
    }
    redacted = _redact_json(env)
    assert isinstance(redacted, dict)
    assert sorted(redacted) == sorted(env)
    assert redacted["password"] == redacted["DB_PASSWORD"] == "[REDACTED]"
    assert {key: redacted[key] for key in env if "PASSWORD" not in key.upper()} == {
        key: value for key, value in env.items() if "PASSWORD" not in key.upper()
    }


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


def _cells_and_bytes(base: Path) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    conn = sqlite3.connect(f"file:{os.environ['ISSUE_MEMORY_DB_PATH']}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            cursor = conn.execute(f'SELECT * FROM "{table}"')
            columns = [item[0] for item in cursor.description]
            for row in cursor.fetchall():
                for column, value in zip(columns, row):
                    if isinstance(value, bytes):
                        value = value.decode("utf-8", "replace")
                    if isinstance(value, str):
                        found.append((f"{table}.{column}", value.lower()))
    finally:
        conn.close()
    for path in sorted(base.rglob("*")):
        if path.is_file():
            found.append((f"file:{path.name}", path.read_bytes().decode("latin-1").lower()))
    return found


def test_secret_json_key_reaches_no_cell_fingerprint_or_variant_key(memory_env: Path) -> None:
    app = IssueMemoryApp()
    error = "ModuleNotFoundError: No module named 'keyprobe'"
    # issue_match alone once logged the key in retrieval_events.env_fingerprint.
    match = app.issue_match(error_text=error, env_json=json.dumps({G: "1"}))
    assert match["query_profile"]["env_fingerprint"] == make_env_fingerprint(
        sanitize_json_text(json.dumps({G: "1"}))
    )
    env = {"outer": {G: 1}, "CUDA_VISIBLE_DEVICES": "0"}
    stored = app.issue_record_resolution(
        title="Key probe", raw_error=error, canonical_fix="Install keyprobe.",
        prevention_rule="Pin keyprobe.", env_json=json.dumps(env),
    )
    assert stored["pattern_id"]
    cells = _cells_and_bytes(memory_env)
    assert [location for location, text in cells if "qzx" in text] == []
    conn = sqlite3.connect(f"file:{os.environ['ISSUE_MEMORY_DB_PATH']}?mode=ro", uri=True)
    try:
        env_json, env_fingerprint = conn.execute(
            "SELECT env_json, env_fingerprint FROM issue_episodes"
        ).fetchone()
        variant_keys = [row[0] for row in conn.execute("SELECT variant_key FROM issue_variants")]
    finally:
        conn.close()
    assert json.loads(env_json) == {"outer": {"[REDACTED]": 1}, "CUDA_VISIBLE_DEVICES": "0"}
    assert variant_keys and all("qzx" not in key.lower() for key in variant_keys)
    # A later query with the same env gets the record's fingerprint (redaction is idempotent).
    again = app.issue_match(error_text=error, env_json=json.dumps(env))
    assert again["query_profile"]["env_fingerprint"] == env_fingerprint


# JSON values that are kept: long readable words and revision hashes.
KEPT_JSON_ROWS: list[tuple[str, str, str]] = [
    ("long-word", "FEATURE_FLAG", "internationalization_enabled"),
    ("22-letter word", "NAME", "counterrevolutionaries_wx"),
    ("B22", "GIT_COMMIT", H40.upper()),
    ("B23", "sha256", H64),
    ("B24", "GIT_SHA1", H40),
]
REDACTED_JSON_ROWS: list[tuple[str, str, str]] = [
    ("23-letter word", "NAME", "abcdefghijklmnopqrstuvw_xy"),
    ("65 hex", "GIT_COMMIT", H64 + "0"),
    ("SHA-prefixed word", "SHARED_VALUE", H40),
    ("hex under a non-revision key", "BUILD_ID", H40.upper()),
]


@pytest.mark.parametrize(("row", "key", "value"), KEPT_JSON_ROWS, ids=[r[0] for r in KEPT_JSON_ROWS])
def test_format_json_values_that_are_kept(row: str, key: str, value: str) -> None:
    assert _redact_json({key: value}) == {key: value}, row


@pytest.mark.parametrize(("row", "key", "value"), REDACTED_JSON_ROWS, ids=[r[0] for r in REDACTED_JSON_ROWS])
def test_format_json_values_that_are_redacted(row: str, key: str, value: str) -> None:
    assert _redact_json({key: value}) == {key: "[REDACTED]"}, row


def test_hex_under_a_revision_word_is_still_secret_next_to_a_secret_word() -> None:
    kept = {"CI_COMMIT_SHA": "385d202abcdef0123456789abcdef0123456789a", "ARTIFACT_SHA256": "a" * 64}
    assert json.loads(sanitize_json_text(json.dumps(kept))) == kept
    secret = {"WEBHOOK_SECRET_SHA256": "b" * 64, "HMAC_KEY_SHA256": "c" * 64, "SIGNING_SHA": "d" * 40}
    assert json.loads(sanitize_json_text(json.dumps(secret))) == {key: "[REDACTED]" for key in secret}


def test_long_words_are_kept_only_when_they_read_like_words() -> None:
    kept = {"A": "counterrevolutionaries_flag", "B": "internationalization_enabled"}
    assert json.loads(sanitize_json_text(json.dumps(kept))) == kept
    # 17 to 22 random lowercase letters in a value of 24+ characters.
    random_words = {"C": "qwrtzpsdfghkjlmnbvcxq_mode", "D": "mode-xkcdqwrtzplmnbvhgfds"}
    assert json.loads(sanitize_json_text(json.dumps(random_words))) == {
        key: "[REDACTED]" for key in random_words
    }
