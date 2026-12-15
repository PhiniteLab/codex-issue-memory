from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

from experiments.build_paper_benchmark import (
    FEEDBACK_ALLOWED_RANGES,
    FULL_TARGETS,
    PARAPHRASE_TYPES,
    REQUIRED_FIELDS,
    build_dataset,
    validate_benchmark_dir,
    validate_rows,
    write_dataset,
)


def test_smoke_generation_is_deterministic_and_schema_valid() -> None:
    first = build_dataset("smoke", seed=0)
    second = build_dataset("smoke", seed=0)

    assert first == second
    validation = validate_rows(first, scale="smoke")
    assert validation["counts"]["memories.jsonl"] == 16
    assert validation["counts"]["paraphrases.jsonl"] == 96

    for filename, rows in first.items():
        assert rows, filename
        required = REQUIRED_FIELDS[filename]
        for row in rows:
            assert required <= row.keys(), f"{filename} missing {required - row.keys()}"


def test_full_generation_meets_paper_scale_targets() -> None:
    rows = build_dataset("full", seed=0)
    validation = validate_rows(rows, scale="full")

    for filename, minimum in FULL_TARGETS.items():
        assert validation["counts"][filename] >= minimum


def test_every_base_query_has_required_paraphrase_types() -> None:
    rows = build_dataset("full", seed=0)
    paraphrases_by_base: dict[str, list[str]] = defaultdict(list)
    for row in rows["paraphrases.jsonl"]:
        paraphrases_by_base[row["base_query_id"]].append(row["paraphrase_type"])

    assert set(paraphrases_by_base) == {row["query_id"] for row in rows["queries.jsonl"]}
    for paraphrase_types in paraphrases_by_base.values():
        assert len(paraphrase_types) >= 4
        assert set(PARAPHRASE_TYPES) <= set(paraphrase_types)


def test_hard_negatives_force_abstention_and_confusable_memory() -> None:
    rows = build_dataset("full", seed=0)
    memory_ids = {row["memory_id"] for row in rows["memories.jsonl"]}

    for row in rows["hard_negatives.jsonl"]:
        assert row["expected_decision"] == "abstain"
        assert row["gold_memory_id"] is None
        assert row["confusable_memory_id"] in memory_ids
        assert row["wrong_root_cause_family"]


def test_feedback_distribution_matches_required_ranges() -> None:
    rows = build_dataset("full", seed=0)
    feedback_counts = Counter(row["feedback_type"] for row in rows["feedback_replay.jsonl"])
    total = sum(feedback_counts.values())

    for feedback_type, (low, high) in FEEDBACK_ALLOWED_RANGES.items():
        share = feedback_counts[feedback_type] / total
        assert low <= share <= high, (feedback_type, share)


def test_write_dataset_manifest_and_directory_validation(tmp_path: Path) -> None:
    output_dir = tmp_path / "paper_benchmark"
    rows = build_dataset("smoke", seed=0)
    manifest = write_dataset(output_dir, rows, scale="smoke", seed=0)

    assert manifest["bootstrap_resamples_default"] == 1000
    assert (output_dir / "manifest.json").exists()
    assert validate_benchmark_dir(output_dir, scale="smoke")["counts"] == manifest["counts"]

    manifest_on_disk = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_on_disk["schema_version"] == "paper_benchmark_v1"
    assert manifest_on_disk["counts"]["bandit_seeds.jsonl"] >= 10
