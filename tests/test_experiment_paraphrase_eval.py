from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from experiments.run_paraphrase_eval import (
    PARAPHRASE_METHODS,
    evaluate_paraphrase,
    write_paraphrase_outputs,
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
        data_dir / "queries.jsonl",
        [
            {
                "query_id": "q1",
                "query_text": "backup failed because backup root was never created",
                "gold_memory_id": "mem_1",
                "expected_decision": "match",
            },
            {
                "query_id": "q2",
                "query_text": "invalid config key from deprecated plugin schema",
                "gold_memory_id": "mem_2",
                "expected_decision": "match",
            },
        ],
    )
    _write_jsonl(
        data_dir / "paraphrases.jsonl",
        [
            {
                "query_id": "p1",
                "base_query_id": "q1",
                "paraphrase_type": "short_natural_language",
                "query_text": "backup command reports missing directory because root was never created",
                "gold_memory_id": "mem_1",
                "expected_decision": "match",
            },
            {
                "query_id": "p2",
                "base_query_id": "q2",
                "paraphrase_type": "short_natural_language",
                "query_text": "deprecated issue_memory config key breaks schema parsing",
                "gold_memory_id": "mem_2",
                "expected_decision": "match",
            },
            {
                "query_id": "p3",
                "base_query_id": "q1",
                "paraphrase_type": "misleading",
                "query_text": "mentions missing backup directory but asks about a different root cause",
                "gold_memory_id": None,
                "expected_decision": "abstain",
            },
        ],
    )
    return data_dir


def test_paraphrase_eval_writes_outputs_and_reports_extra_method(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)
    rows = evaluate_paraphrase(data_dir, None, seed=0)

    assert [row["method"] for row in rows] == list(PARAPHRASE_METHODS)
    oracle = next(row for row in rows if row["method"] == "oracle_upper_bound")
    assert oracle["Recall@1 original"] == 1.0
    assert oracle["misleading_paraphrase_false_positive_rate"] == 0.0
    full_rscb = next(row for row in rows if row["method"] == "full_rscb_mc")
    assert full_rscb["status"] in {"applicable", "not_applicable"}

    lexical = next(row for row in rows if row["method"] == "lexical_only")
    assert isinstance(lexical["misleading_paraphrase_false_positive_rate"], float)

    output_dir = tmp_path / "reports" / "paper"
    write_paraphrase_outputs(rows, output_dir)
    assert (output_dir / "paraphrase_results.csv").exists()
    assert (output_dir / "paraphrase_results.json").exists()
    assert (output_dir / "paraphrase_results.md").exists()


def test_paraphrase_eval_empty_input_is_safe(tmp_path: Path) -> None:
    data_dir = tmp_path / "empty"
    data_dir.mkdir()

    rows = evaluate_paraphrase(data_dir, None, seed=0)

    assert len(rows) == len(PARAPHRASE_METHODS)
    for row in rows:
        if row["status"] == "not_applicable":
            assert row["Recall@1 original"] == "not_applicable"
        else:
            assert row["original_query_count"] == 0
            assert row["paraphrase_query_count"] == 0
            assert row["Recall@1 original"] == 0.0
            assert row["Recall@1 paraphrase"] == 0.0
            assert row["MRR original"] == 0.0
            assert row["MRR paraphrase"] == 0.0
            assert row["paraphrase_drop_percent"] == 0.0
            assert row["misleading_paraphrase_false_positive_rate"] == 0.0
