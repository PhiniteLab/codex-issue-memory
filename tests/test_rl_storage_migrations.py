from __future__ import annotations

from pathlib import Path

import pytest

from codex_issue_memory.migrations import MigrationRunner
from codex_issue_memory.storage import IssueMemoryStore


RL_TABLES = {
    "rl_policy_decisions",
    "rl_reward_components",
    "experiment_runs",
    "experiment_metrics",
    "algorithm_comparison_results",
}


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> IssueMemoryStore:
    base = tmp_path / "issue-memory-rl-migrate"
    monkeypatch.setenv("ISSUE_MEMORY_HOME", str(base / "share"))
    monkeypatch.setenv("ISSUE_MEMORY_DB_PATH", str(base / "share" / "issue_memory.sqlite3"))
    monkeypatch.setenv("ISSUE_MEMORY_STATE_DIR", str(base / "state"))
    monkeypatch.setenv("ISSUE_MEMORY_BACKUP_DIR", str(base / "share" / "backups"))
    monkeypatch.setenv("ISSUE_MEMORY_LOG_DIR", str(base / "state" / "log"))
    return IssueMemoryStore.from_env()


def _table_names(store: IssueMemoryStore) -> set[str]:
    with store.managed_connection() as conn:
        return {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }


def test_rl_logging_migration_is_next_non_colliding_version() -> None:
    migrations = MigrationRunner().list_migrations()
    versions = [migration.version for migration in migrations]
    names_by_version = {migration.version: migration.resource_name for migration in migrations}

    assert versions == sorted(versions)
    assert len(versions) == len(set(versions))
    assert names_by_version[15] == "015_rl_storage_logging.sql"


def test_fresh_initialization_creates_rl_logging_tables(store: IssueMemoryStore) -> None:
    store.initialize()

    schema = store.schema_state()
    assert schema.current_version == 15
    assert schema.applied_count == 14
    assert RL_TABLES.issubset(_table_names(store))

    with store.managed_connection() as conn:
        metadata = conn.execute(
            "SELECT value FROM app_metadata WHERE key = 'rl_storage_logging'"
        ).fetchone()
        policy_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(rl_policy_decisions)").fetchall()
        }
        metric_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(experiment_metrics)").fetchall()
        }

    assert metadata is not None
    assert metadata["value"] == "enabled"
    assert {"state_json", "action_scores_json", "risk_estimate"}.issubset(
        policy_columns
    )
    assert {"ci_low", "ci_high", "method_name", "split_name"}.issubset(
        metric_columns
    )


def test_upgrade_from_previous_schema_adds_rl_logging_tables(store: IssueMemoryStore) -> None:
    store.migrate(target_version=14)
    assert store.schema_state().current_version == 14
    assert RL_TABLES.isdisjoint(_table_names(store))

    upgraded = store.migrate()

    assert upgraded.current_version == 15
    assert RL_TABLES.issubset(_table_names(store))
