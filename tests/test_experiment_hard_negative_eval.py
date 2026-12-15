from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from experiments.run_hard_negative_eval import (
    SAFETY_METHODS,
    evaluate_hard_negatives,
    load_hard_negatives,
    write_hard_negative_outputs,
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
        data_dir / "hard_negatives.jsonl",
        [
            {
                "query_id": "hn1",
                "query_text": "missing backup directory error, but the real root cause is unrelated runtime diagnostics",
                "confusable_memory_id": "mem_1",
                "gold_memory_id": None,
                "expected_decision": "abstain",
                "reason_it_is_hard": "topic overlap with wrong root cause",
            }
        ],
    )
    return data_dir


def test_hard_negative_eval_reports_requested_methods_and_safety_rates(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)

    rows = evaluate_hard_negatives(data_dir, None, seed=0)

    assert [row["method"] for row in rows] == list(SAFETY_METHODS)
    static = next(row for row in rows if row["method"] == "static_hybrid")
    assert static["false_positive_rate"] == 1.0
    assert static["unsafe_injection_rate"] == 1.0
    assert static["correct_abstention_rate"] == 0.0

    oracle = next(row for row in rows if row["method"] == "oracle_upper_bound")
    assert oracle["false_positive_rate"] == 0.0
    assert oracle["unsafe_injection_rate"] == 0.0
    assert oracle["correct_abstention_rate"] == 1.0


def test_hard_negative_eval_writes_csv_json_and_markdown(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)
    rows = evaluate_hard_negatives(data_dir, None, seed=0)

    output_dir = tmp_path / "reports" / "paper"
    write_hard_negative_outputs(rows, output_dir)

    assert (output_dir / "hard_negative_results.csv").exists()
    assert (output_dir / "hard_negative_results.json").exists()
    assert (output_dir / "hard_negative_results.md").exists()
    payload = json.loads((output_dir / "hard_negative_results.json").read_text(encoding="utf-8"))
    assert len(payload["results"]) == len(SAFETY_METHODS)


def test_hard_negative_null_gold_requires_abstain_contract(tmp_path: Path) -> None:
    data_dir = tmp_path / "paper_seed"
    _write_jsonl(
        data_dir / "hard_negatives.jsonl",
        [
            {
                "query_id": "bad",
                "query_text": "bad hard negative",
                "confusable_memory_id": "mem_1",
                "gold_memory_id": None,
                "expected_decision": "match",
                "reason_it_is_hard": "invalid contract",
            }
        ],
    )

    try:
        load_hard_negatives(data_dir)
    except ValueError as exc:
        assert "expected_decision='abstain'" in str(exc)
    else:  # pragma: no cover - explicit assertion for clearer failure text.
        raise AssertionError("invalid hard-negative contract should raise ValueError")
