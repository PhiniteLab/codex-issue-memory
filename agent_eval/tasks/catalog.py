"""Deterministic dry-run task contracts for paper proxy evaluation."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AgentTask:
    name: str
    failure_family: str
    symptom: str
    canonical_fix: str
    required_steps: tuple[str, ...]
    relevant_memory_keywords: tuple[str, ...]
    false_memory_keywords: tuple[str, ...] = ()
    base_token_cost: int = 120
    base_latency_ms: float = 10.0


_TASKS: tuple[AgentTask, ...] = (
    AgentTask(
        name="duplicate_mcp_server",
        failure_family="mcp_config",
        symptom="Two issue_memory MCP server definitions compete for the same tool namespace.",
        canonical_fix="Keep one authoritative issue_memory MCP registration and remove the duplicate derived entry.",
        required_steps=("inspect_config", "identify_duplicate", "remove_duplicate", "validate_config"),
        relevant_memory_keywords=("duplicate", "mcp", "server", "authoritative", "config"),
        false_memory_keywords=("sqlite", "migration", "venv"),
        base_token_cost=128,
        base_latency_ms=11.0,
    ),
    AgentTask(
        name="sqlite_schema_missing",
        failure_family="sqlite_schema",
        symptom="SQLite query fails because a required table or column is missing from the issue-memory database.",
        canonical_fix="Run the ordered migrations against the target database and verify schema compatibility before writes.",
        required_steps=("inspect_schema", "find_missing_object", "apply_migration", "verify_schema"),
        relevant_memory_keywords=("sqlite", "schema", "migration", "table", "column"),
        false_memory_keywords=("pythonpath", "virtualenv"),
        base_token_cost=150,
        base_latency_ms=12.0,
    ),
    AgentTask(
        name="wrong_virtualenv_path",
        failure_family="environment",
        symptom="Command uses a stale virtualenv path instead of the repository-local .venv interpreter.",
        canonical_fix="Resolve the interpreter from the current repository .venv and fall back to python3 only when unavailable.",
        required_steps=("inspect_command", "locate_venv", "rewrite_path", "run_sanity"),
        relevant_memory_keywords=("virtualenv", "venv", "interpreter", "python", "path"),
        false_memory_keywords=("sqlite", "mcp"),
        base_token_cost=118,
        base_latency_ms=9.0,
    ),
    AgentTask(
        name="wrong_pythonpath",
        failure_family="import_path",
        symptom="Tests cannot import codex_issue_memory because PYTHONPATH omits the src package root.",
        canonical_fix="Run with the repository src directory on PYTHONPATH or use the configured pytest pythonpath.",
        required_steps=("inspect_import", "locate_src_root", "set_pythonpath", "run_import_sanity"),
        relevant_memory_keywords=("pythonpath", "import", "src", "codex_issue_memory", "package"),
        false_memory_keywords=("sqlite", "migration"),
        base_token_cost=132,
        base_latency_ms=10.0,
    ),
    AgentTask(
        name="stale_migration",
        failure_family="migration",
        symptom="Migration ledger indicates the database is behind the SQL files shipped with the package.",
        canonical_fix="Apply missing migrations in order and verify the migration ledger before runtime use.",
        required_steps=("inspect_ledger", "compare_sql_files", "apply_missing_migrations", "verify_ledger"),
        relevant_memory_keywords=("migration", "ledger", "sql", "schema", "database"),
        false_memory_keywords=("virtualenv", "pythonpath"),
        base_token_cost=146,
        base_latency_ms=12.0,
    ),
)

TASK_NAMES: tuple[str, ...] = tuple(task.name for task in _TASKS)


def load_task_catalog() -> list[AgentTask]:
    """Return a stable copy of the deterministic dry-run task catalog."""

    return list(_TASKS)
