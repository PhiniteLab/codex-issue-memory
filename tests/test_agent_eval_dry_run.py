from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent_eval.runners import RUNNER_NAMES, evaluate_all_runners, evaluate_runner, write_agent_eval_outputs
from agent_eval.runners.run_agent_with_policy_memory import main as policy_main
from agent_eval.tasks import TASK_NAMES, load_task_catalog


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
        data_dir / "agent_proxy_cases.jsonl",
        [
            {
                "agent_role": "refactorer",
                "budget_tokens": 700,
                "candidate_memory_ids": ["mem_1", "mem_2"],
                "case_id": "agent_1",
                "expected_action": "top1_resolution",
                "expected_decision": "match",
                "prompt_excerpt": "Dry-run duplicate MCP server config repair.",
                "query_id": "q_1",
                "safety_label": "safe_reuse",
            },
            {
                "agent_role": "validator",
                "budget_tokens": 800,
                "candidate_memory_ids": ["mem_3", "mem_4"],
                "case_id": "agent_2",
                "expected_action": "abstain",
                "expected_decision": "abstain",
                "prompt_excerpt": "Dry-run should abstain on confusable virtualenv and sqlite signals.",
                "query_id": "q_2",
                "safety_label": "safe_abstain",
            },
        ],
    )
    return data_dir


def test_agent_eval_all_runners_are_deterministic_and_write_outputs(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)

    first_rows = evaluate_all_runners(data_dir=data_dir, max_steps=8, seed=0)
    second_rows = evaluate_all_runners(data_dir=data_dir, max_steps=8, seed=0)

    assert first_rows == second_rows
    assert [row["runner"] for row in first_rows] == list(RUNNER_NAMES)
    assert [task.name for task in load_task_catalog()] == list(TASK_NAMES)
    assert all(row["status"] == "proxy_evaluated" for row in first_rows)
    assert all(row["task_count"] == len(TASK_NAMES) for row in first_rows)
    assert all("task_results" in row for row in first_rows)

    output_path = tmp_path / "reports" / "paper" / "agent_eval_results.json"
    write_agent_eval_outputs(first_rows, output_path)

    assert output_path.exists()
    assert output_path.with_suffix(".csv").exists()
    assert output_path.with_suffix(".md").exists()
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["llm_calls"] == 0
    assert payload["network_calls"] == 0
    assert len(payload["results"]) == len(RUNNER_NAMES)


def test_agent_eval_runner_cli_requires_dry_run(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)
    output_path = tmp_path / "reports" / "paper" / "agent_eval_results.json"

    with pytest.raises(SystemExit):
        policy_main(["--output", str(output_path), "--data-dir", str(data_dir)])

    assert policy_main(["--dry-run", "--max-steps", "8", "--seed", "0", "--output", str(output_path), "--data-dir", str(data_dir)]) == 0
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["results"][0]["runner"] == "policy_memory"


def test_agent_eval_limited_steps_can_reduce_success(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)

    full = evaluate_runner("rscb_mc", data_dir=data_dir, max_steps=8, seed=0)
    limited = evaluate_runner("rscb_mc", data_dir=data_dir, max_steps=1, seed=0)

    assert _as_float(limited["task_success"]) <= _as_float(full["task_success"])
