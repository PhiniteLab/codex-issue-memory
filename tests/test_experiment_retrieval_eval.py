from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from experiments.run_retrieval_eval import (
    RETRIEVAL_METHODS,
    evaluate_retrieval,
    write_retrieval_outputs,
)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def _sample_data_dir(tmp_path: Path) -> Path:
    data_dir = tmp_path / "paper_seed"
    _write_jsonl(
        data_dir / "memories.jsonl",
        [
            {
                "memory_id": "mem_1",
                "canonical_issue": "missing backup directory",
                "textual_resolution": "Create the backup directory before running backup.",
                "failure_family": "backup",
                "root_cause": "backup root was never created",
                "tags": ["backup"],
            },
            {
                "memory_id": "mem_2",
                "canonical_issue": "invalid config key",
                "textual_resolution": "Replace deprecated config keys.",
                "failure_family": "config_schema",
                "root_cause": "TOML used a deprecated plugin key",
                "tags": ["config"],
            },
        ],
    )
    _write_jsonl(
        data_dir / "memory_variants.jsonl",
        [
            {
                "memory_id": "mem_1",
                "variant_id": "var_1",
                "variant_text": "backup root was never created and directory is missing",
            }
        ],
    )
    _write_jsonl(
        data_dir / "queries.jsonl",
        [
            {
                "query_id": "q1",
                "query_text": "backup failed because backup root was never created",
                "error_message": "FileNotFoundError: backup directory does not exist",
                "stack_trace": "backup.py:create_backup",
                "command": "issue-memory-maint backup",
                "file_path": "src/codex_issue_memory/backup.py",
                "repo_name": "pythalab-codex-issue-memory",
                "gold_memory_id": "mem_1",
                "expected_decision": "match",
            },
            {
                "query_id": "q2",
                "query_text": "invalid config key from deprecated plugin schema",
                "error_message": "ValueError: unknown issue_memory config key",
                "stack_trace": "settings.py:parse_toml",
                "command": "scripts/verify_install.sh",
                "file_path": "templates/config.toml",
                "repo_name": "pythalab-codex-issue-memory",
                "gold_memory_id": "mem_2",
                "expected_decision": "match",
            },
        ],
    )
    return data_dir


def test_retrieval_eval_writes_all_requested_outputs(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)
    rows = evaluate_retrieval(data_dir, None, seed=0)

    assert [row["method"] for row in rows] == list(RETRIEVAL_METHODS)
    assert all(row["status"] == "applicable" for row in rows)
    oracle = next(row for row in rows if row["method"] == "oracle_upper_bound")
    assert oracle["Recall@1"] == 1.0
    assert oracle["Top-1 accuracy"] == 1.0

    output_dir = tmp_path / "reports" / "paper"
    write_retrieval_outputs(rows, output_dir)

    assert (output_dir / "retrieval_results.csv").exists()
    assert (output_dir / "retrieval_results.json").exists()
    assert (output_dir / "retrieval_results.md").exists()
    payload = json.loads((output_dir / "retrieval_results.json").read_text(encoding="utf-8"))
    assert len(payload["results"]) == len(RETRIEVAL_METHODS)


def test_retrieval_eval_empty_input_is_safe(tmp_path: Path) -> None:
    data_dir = tmp_path / "empty"
    data_dir.mkdir()

    rows = evaluate_retrieval(data_dir, None, seed=0)

    assert len(rows) == len(RETRIEVAL_METHODS)
    for row in rows:
        assert row["query_count"] == 0
        assert row["Recall@1"] == 0.0
        assert row["Recall@3"] == 0.0
        assert row["MRR"] == 0.0
        assert row["nDCG@3"] == 0.0
        assert row["Top-1 accuracy"] == 0.0
        assert row["mean_latency_ms"] == 0.0
