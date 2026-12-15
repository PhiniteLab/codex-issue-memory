from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from experiments.run_context_budget_eval import CONTEXT_MODES, evaluate_context_budget, write_context_budget_outputs


def _as_float(value: object) -> float:
    assert isinstance(value, (int, float))
    return float(value)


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
                "canonical_issue": "duplicate mcp server",
                "textual_resolution": "Remove the duplicate MCP server registration.",
                "failure_family": "mcp_config",
                "root_cause": "Two MCP server blocks define the same issue_memory tool namespace.",
                "safety_notes": "Only apply when both registrations are present.",
                "tags": ["mcp", "config"],
            },
            {
                "memory_id": "mem_2",
                "canonical_issue": "sqlite schema missing",
                "textual_resolution": "Apply ordered schema migrations.",
                "failure_family": "sqlite_schema",
                "root_cause": "The database is missing a required table.",
                "safety_notes": "Verify database path and migration ledger first.",
                "tags": ["sqlite", "migration"],
            },
            {
                "memory_id": "mem_3",
                "canonical_issue": "wrong pythonpath",
                "textual_resolution": "Run with src on PYTHONPATH.",
                "failure_family": "import_path",
                "root_cause": "The package root was not importable.",
                "safety_notes": "Do not rename codex_issue_memory.",
                "tags": ["pythonpath", "src"],
            },
        ],
    )
    _write_jsonl(
        data_dir / "context_budget_cases.jsonl",
        [
            {
                "case_id": "cb_1",
                "query_id": "q_1",
                "available_memory_ids": ["mem_1", "mem_2", "mem_3"],
                "expected_safe_mode": "top1_resolution",
                "expected_unsafe_modes": ["top3_summary"],
                "gold_memory_id": "mem_1",
                "token_budget": 512,
            },
            {
                "case_id": "cb_2",
                "query_id": "q_2",
                "available_memory_ids": ["mem_2", "mem_1", "mem_3"],
                "expected_safe_mode": "no_memory",
                "expected_unsafe_modes": ["top1_resolution", "top3_summary"],
                "gold_memory_id": "mem_2",
                "token_budget": 512,
            },
        ],
    )
    return data_dir


def test_context_budget_eval_writes_proxy_outputs(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)

    rows = evaluate_context_budget(data_dir, seed=0)

    assert [row["mode"] for row in rows] == list(CONTEXT_MODES)
    assert all(row["status"] == "proxy_evaluated" for row in rows)
    no_memory = next(row for row in rows if row["mode"] == "no_memory")
    full_trace = next(row for row in rows if row["mode"] == "full_episode_trace")
    assert no_memory["estimated_token_cost"] == 0.0
    assert _as_float(full_trace["estimated_token_cost"]) > _as_float(no_memory["estimated_token_cost"])

    output_dir = tmp_path / "reports" / "paper"
    write_context_budget_outputs(rows, output_dir)

    assert (output_dir / "context_budget_results.csv").exists()
    assert (output_dir / "context_budget_results.json").exists()
    assert (output_dir / "context_budget_results.md").exists()
    assert (output_dir / "stage_14_context_budget_agent_dry_run.md").exists()
    payload = json.loads((output_dir / "context_budget_results.json").read_text(encoding="utf-8"))
    assert payload["llm_calls"] == 0
    assert payload["network_calls"] == 0
    assert len(payload["results"]) == len(CONTEXT_MODES)


def test_context_budget_eval_empty_input_is_safe(tmp_path: Path) -> None:
    data_dir = tmp_path / "empty"
    data_dir.mkdir()

    rows = evaluate_context_budget(data_dir, seed=0)

    assert len(rows) == len(CONTEXT_MODES)
    assert all(row["case_count"] == 0 for row in rows)
    assert all(row["expected_success_proxy"] == 0.0 for row in rows)
    assert all(row["false_positive_influence_proxy"] == 0.0 for row in rows)
