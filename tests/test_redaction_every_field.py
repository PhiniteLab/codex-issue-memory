"""Every caller-supplied string of every MCP tool, seeded with every secret format.

Each field gets a benign marker plus a secret in one format, with a canary unique
to (tool, field, format). After all tools have run, every cell of every table
(FTS shadow tables included) and the raw bytes of every file under the store root
are scanned: no canary may appear, and each field's marker must have landed
somewhere (or be listed in NOT_STORED), so a field that is dropped or rejected
cannot pass the scan vacuously. The field list is read from the tool signatures.
"""

from __future__ import annotations

import inspect
import json
import sqlite3
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from codex_issue_memory.app import IssueMemoryApp
from codex_issue_memory.services.consolidation_service import ConsolidationPlan

# Format id -> template; ``{c}`` is the canary.
FORMATS: dict[str, str] = {
    "env_upper": "DB_PASSWORD={c}",
    "env_lower": "db_password={c}",
    "aws_file": "aws_secret_access_key = {c}",
    "yaml": "db:\n  db_password: {c}",
    "json_key": '{{"password": "{c}"}}',
    "repr_key": "{{'api_key': '{c}'}}",
    "glued": "PGPASSWORD={c} psql",
    "basic": "Authorization: Basic {c}",
    "auth_token": "authorization: token {c}",
    "bearer": "curl -H 'Bearer {c}'",
    "url_password": "https://user:{c}@git.example.com/o/r.git",
    "url_token": "https://{c}@git.example.com/o/r.git",
    "quoted_space": 'DB_PASSWORD="correct horse {c}"',
    "comma": "API_TOKEN=ab,{c}",
    "pem": "-----BEGIN RSA PRIVATE KEY-----\n{c}\n-----END RSA PRIVATE KEY-----",
    "pem_truncated": "-----BEGIN OPENSSH PRIVATE KEY-----\n{c}",
    "pgp": "-----BEGIN PGP PRIVATE KEY BLOCK-----\n{c}\n-----END PGP PRIVATE KEY BLOCK-----",
    "vendor": "ghp_{c}",
    # Forms that once leaked: vendor-token URL user, auth scheme after a name, ``:=``, YAML block.
    "url_key_user": "s3n://AKIAZZZZZZZZZZZZZZZZ:{c}@my-bucket/x.csv",
    "url_vendor_user": "https://ghp_ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ:{c}@github.com/o/r.git",
    "auth_equals": "{{Authorization=Bearer {c}}}",
    "name_bearer": "ACCESS_TOKEN: Bearer {c}",
    "name_basic": "api_token=Basic {c}",
    "walrus": 'dbPassword := "{c}"',
    "yaml_block": "db:\n  db_password: |\n    {c}\n  user: app",
}

# Parameters validated against a fixed vocabulary: a seeded value is rejected
# (test_vocabulary_parameters_reject_a_seeded_value), so they are not seeded here.
ENUM_PARAMETERS = {
    "issue_feedback": {"feedback_type", "actor"},
    "issue_set_preference": {"mode"},
    "issue_review_resolve": {"decision"},
}
# Fields whose value is not stored in any cell (read-only tools, or a value that
# only selects or ranks). Their canaries are still scanned for.
NOT_STORED = {
    # issue_match keeps only an env fingerprint (a label of the first JSON
    # tokens and a digest) and a repo fingerprint, never the raw values.
    ("issue_match", "env_json"),
    ("issue_match", "git_commit"),
    # Read-only tools.
    ("issue_guardrails", "*"),
    ("issue_list_preferences", "*"),
    ("issue_recent", "*"),
    ("issue_review_queue", "*"),
}


def _string_fields(tool: str) -> list[str]:
    signature = inspect.signature(getattr(IssueMemoryApp, tool))
    return [
        name
        for name, parameter in signature.parameters.items()
        if parameter.annotation in ("str", str)
        and name not in ENUM_PARAMETERS.get(tool, set())
    ]


def _marker(tool: str, field: str) -> str:
    return "mk" + "".join(ch for ch in f"{tool}{field}" if ch.isalnum()).lower()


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


class _Seeder:
    def __init__(self) -> None:
        self.canaries: dict[str, tuple[str, str, str]] = {}
        self.markers: dict[str, tuple[str, str]] = {}

    def args(self, tool: str, format_id: str, **fixed: Any) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for field in _string_fields(tool):
            if field in fixed:
                continue
            canary = f"Zq{len(self.canaries):04d}Cnry7Tail{format_id[:3].upper()}x9Q"
            self.canaries[canary.lower()] = (tool, field, format_id)
            marker = _marker(tool, field)
            self.markers[marker] = (tool, field)
            secret = FORMATS[format_id].format(c=canary)
            if field == "env_json":
                values[field] = json.dumps({"NOTE": f"{marker} {secret}", "DB_PWD": canary})
            else:
                values[field] = f"{marker} {secret}"
        values.update(fixed)
        return values


def _stored_text(base: Path, db_path: Path) -> list[tuple[str, str]]:
    """(location, lowercased text) for every table cell and every file under base."""
    found: list[tuple[str, str]] = []
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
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


def test_every_caller_field_of_every_tool_is_redacted_before_storage(memory_env: Path) -> None:
    app = IssueMemoryApp()
    seed = _Seeder()
    anchor_error = "ModuleNotFoundError: No module named 'anchorpkg'"
    app.issue_record_resolution(
        title="Anchor", raw_error=anchor_error, canonical_fix="Install anchorpkg.",
        prevention_rule="Pin anchorpkg.",
    )
    for format_id in FORMATS:
        stored = app.issue_record_resolution(**seed.args("issue_record_resolution", format_id))
        assert stored["pattern_id"]
        forced_plan = ConsolidationPlan(
            matched_pattern_id=None,
            matched_variant_id=None,
            pattern_signature=f"review-{format_id}",
            proposed_pattern_key=f"review-{format_id}",
            proposed_variant_key=f"review-variant-{format_id}",
            match_strategy="new_pattern",
            variant_strategy="new_variant_review",
            consolidation_score=0.71,
            reasons=["manual-review-required"],
            requires_review=True,
        )
        with mock.patch.object(
            app.record_service.consolidation_service, "plan", return_value=forced_plan
        ):
            app.issue_record_resolution(**seed.args("issue_record_resolution", format_id))
        assert app.issue_match(**seed.args("issue_match", format_id))["retrieval_event_id"]
        # Feedback needs a logged candidate: use a query that finds the anchor.
        event_id = int(app.issue_match(error_text=anchor_error)["retrieval_event_id"])
        app.issue_feedback(
            **seed.args(
                "issue_feedback",
                format_id,
                retrieval_event_id=event_id,
                feedback_type="fix_verified",
                candidate_rank=1,
            )
        )
        app.issue_set_preference(**seed.args("issue_set_preference", format_id, mode="prefer"))
        app.issue_search(**seed.args("issue_search", format_id))
        app.issue_guardrails(**seed.args("issue_guardrails", format_id))
        app.issue_list_preferences(**seed.args("issue_list_preferences", format_id))
        app.issue_recent(**seed.args("issue_recent", format_id))
        app.issue_review_queue(**seed.args("issue_review_queue", format_id))
        pending = app.issue_review_queue(status="pending", limit=50)["items"]
        assert pending, format_id
        for item in pending:
            app.issue_review_resolve(
                **seed.args(
                    "issue_review_resolve",
                    format_id,
                    review_id=int(item["id"]),
                    decision="approve",
                )
            )

    import os

    cells = _stored_text(memory_env, Path(os.environ["ISSUE_MEMORY_DB_PATH"]))
    leaks = sorted(
        {
            (location, *origin)
            for canary, origin in seed.canaries.items()
            for location, text in cells
            if canary in text
        }
    )
    assert leaks == [], sorted({(leak[0], leak[3]) for leak in leaks})

    landed = {marker for marker in seed.markers if any(marker in text for _l, text in cells)}
    missing = {
        seed.markers[marker]
        for marker in seed.markers
        if marker not in landed
    }
    expected_missing = {
        (tool, field)
        for tool, field in seed.markers.values()
        if (tool, field) in NOT_STORED or (tool, "*") in NOT_STORED
    }
    assert missing == expected_missing, (
        sorted(missing - expected_missing),
        sorted(expected_missing - missing),
    )
    # Each seeded tool and format was exercised; the scan covered the FTS tables.
    assert len({origin[2] for origin in seed.canaries.values()}) == len(FORMATS)
    assert any(location.startswith("issue_variants_fts") for location, _t in cells)


def test_record_keeps_env_json_valid_json_and_non_secret_fingerprints(memory_env: Path) -> None:
    app = IssueMemoryApp()
    env = {"CONDA_DEFAULT_ENV": "research_environment_2024", "PYTHON_VERSION": "3.12.3"}
    first = app.issue_record_resolution(
        title="Env probe",
        raw_error="ModuleNotFoundError: No module named 'envprobe'",
        canonical_fix="Install envprobe.",
        prevention_rule="Pin envprobe.",
        env_json=json.dumps({**env, "AUTH": "Authorization: Basic Q2FuYXJ5MTA6aHVudGVyMnB3ZA=="}),
    )
    assert first["pattern_id"]
    import os

    conn = sqlite3.connect(f"file:{os.environ['ISSUE_MEMORY_DB_PATH']}?mode=ro", uri=True)
    try:
        env_json, env_fingerprint = conn.execute(
            "SELECT env_json, env_fingerprint FROM issue_episodes"
        ).fetchone()
    finally:
        conn.close()
    stored = json.loads(env_json)  # valid JSON (review m1)
    assert stored == {**env, "AUTH": "Authorization: [REDACTED]"}
    # A query with the same non-secret env gets the same env fingerprint as the record.
    from codex_issue_memory.normalization import build_query_profile

    profile = build_query_profile(
        error_text="ModuleNotFoundError: No module named 'envprobe'",
        env_json=json.dumps(stored),
    )
    assert profile.env_fingerprint == env_fingerprint
    match = app.issue_match(
        error_text="ModuleNotFoundError: No module named 'envprobe'",
        env_json=json.dumps({"AUTH": "Authorization: Basic Q2FuYXJ5MTA6aHVudGVyMnB3ZA==", **env}),
    )
    assert match["query_profile"]["env_fingerprint"] == env_fingerprint


def test_vocabulary_parameters_reject_a_seeded_value(memory_env: Path) -> None:
    app = IssueMemoryApp()
    anchor_error = "ModuleNotFoundError: No module named 'anchorpkg'"
    app.issue_record_resolution(
        title="Anchor", raw_error=anchor_error, canonical_fix="Install anchorpkg.",
        prevention_rule="Pin anchorpkg.",
    )
    event_id = int(app.issue_match(error_text=anchor_error)["retrieval_event_id"])
    seeded = "zz DB_PASSWORD=VocabCanary99x"
    calls = {
        "feedback_type": lambda: app.issue_feedback(
            retrieval_event_id=event_id, feedback_type=seeded, candidate_rank=1
        ),
        "actor": lambda: app.issue_feedback(
            retrieval_event_id=event_id, feedback_type="fix_verified",
            candidate_rank=1, actor=seeded,
        ),
        "mode": lambda: app.issue_set_preference(instruction="Prefer pinning", mode=seeded),
        "decision": lambda: app.issue_review_resolve(review_id=1, decision=seeded),
    }
    assert set(calls) == set().union(*ENUM_PARAMETERS.values())
    for name, call in calls.items():
        with pytest.raises(Exception) as caught:
            call()
        assert "vocabcanary99x" not in str(caught.value).lower(), name


def test_lookup_keys_match_the_redacted_stored_value(memory_env: Path) -> None:
    app = IssueMemoryApp()
    repo = "https://deploy:Pw9LookupSecret@git.example.com/org/repo.git"
    app.issue_set_preference(instruction="Prefer pinning dependencies", repo_name=repo)
    listed = app.issue_list_preferences(repo_name=repo)["rules"]
    assert [rule["instruction"] for rule in listed] == ["Prefer pinning dependencies"]
    assert "Pw9LookupSecret" not in json.dumps(listed)
    guardrails = app.issue_guardrails(
        error_text="ModuleNotFoundError: No module named 'pinpkg'", repo_name=repo
    )
    assert "Prefer pinning dependencies" in json.dumps(guardrails)
