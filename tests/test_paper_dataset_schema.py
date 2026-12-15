from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SEED_DIR = ROOT / "data" / "paper_seed"
CONFIG_DIRS = (ROOT / "configs" / "paper", ROOT / "configs" / "rl")

ALLOWED_ACTIONS = {
    "no_memory",
    "top1_resolution",
    "top3_summary",
    "high_precision_retrieval",
    "high_recall_retrieval",
    "abstain",
    "ask_feedback",
}
ALLOWED_DECISIONS = {"match", "ambiguous", "abstain"}

RL_FEATURES = {
    "top1_score",
    "top2_score",
    "score_margin",
    "candidate_entropy",
    "candidate_count",
    "family_confidence",
    "entity_match_ratio",
    "command_signature_match",
    "path_signature_match",
    "stack_signature_match",
    "session_rejection_count",
    "historical_acceptance_rate",
    "historical_false_positive_rate",
    "estimated_latency_ms",
    "estimated_token_cost",
    "token_budget_remaining",
}

REQUIRED_FIELDS = {
    "memories.jsonl": {
        "memory_id",
        "canonical_issue",
        "textual_resolution",
        "failure_family",
        "root_cause",
        "tags",
        "safety_notes",
        "expected_context_level",
    },
    "queries.jsonl": {
        "query_id",
        "query_text",
        "error_message",
        "stack_trace",
        "command",
        "file_path",
        "repo_name",
        "gold_memory_id",
        "expected_decision",
    },
    "paraphrases.jsonl": {
        "query_id",
        "base_query_id",
        "paraphrase_type",
        "query_text",
        "gold_memory_id",
        "expected_decision",
    },
    "hard_negatives.jsonl": {
        "query_id",
        "query_text",
        "confusable_memory_id",
        "gold_memory_id",
        "expected_decision",
        "reason_it_is_hard",
    },
    "feedback_replay.jsonl": {
        "event_id",
        "query_id",
        "context_features",
        "available_actions",
        "logged_action",
        "feedback_type",
        "expected_decision",
        "latency_ms",
        "token_cost",
        "is_false_positive",
        "is_verified_fix",
        "is_correct_abstain",
    },
    "context_budget_cases.jsonl": {
        "case_id",
        "query_id",
        "gold_memory_id",
        "available_memory_ids",
        "mode_candidates",
        "expected_safe_mode",
        "expected_unsafe_modes",
    },
}

MIN_COUNTS = {
    "memories.jsonl": 8,
    "queries.jsonl": 16,
    "paraphrases.jsonl": 24,
    "hard_negatives.jsonl": 16,
    "feedback_replay.jsonl": 24,
    "context_budget_cases.jsonl": 12,
}

CONFIG_REQUIRED_FIELDS = {
    "seed",
    "method_name",
    "enabled_features",
    "thresholds",
    "reward_parameters",
    "policy_parameters",
    "output_dir",
    "dataset_dir",
}


def load_jsonl(name: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with (SEED_DIR / name).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            assert line.strip(), f"blank line in {name}:{line_number}"
            row = json.loads(line)
            assert isinstance(row, dict), f"expected object in {name}:{line_number}"
            rows.append(row)
    return rows


def test_seed_jsonl_parse_required_fields_and_minimum_counts() -> None:
    for filename, required in REQUIRED_FIELDS.items():
        rows = load_jsonl(filename)
        assert len(rows) >= MIN_COUNTS[filename]
        for row in rows:
            assert required <= row.keys(), (
                f"{filename} missing fields: {required - row.keys()}"
            )


def test_gold_memory_ids_and_allowed_decisions() -> None:
    memory_ids = {row["memory_id"] for row in load_jsonl("memories.jsonl")}
    assert len(memory_ids) == len(load_jsonl("memories.jsonl"))

    for filename in ("queries.jsonl", "paraphrases.jsonl"):
        for row in load_jsonl(filename):
            assert row["expected_decision"] in ALLOWED_DECISIONS
            assert row["gold_memory_id"] in memory_ids

    for row in load_jsonl("hard_negatives.jsonl"):
        assert row["expected_decision"] in ALLOWED_DECISIONS
        assert row["confusable_memory_id"] in memory_ids
        if row["gold_memory_id"] is None:
            assert row["expected_decision"] == "abstain"
        else:
            assert row["gold_memory_id"] in memory_ids


def test_feedback_replay_actions_decisions_and_context_features() -> None:
    query_ids = {row["query_id"] for row in load_jsonl("queries.jsonl")}
    for row in load_jsonl("feedback_replay.jsonl"):
        assert row["query_id"] in query_ids
        assert set(row["available_actions"]) <= ALLOWED_ACTIONS
        assert row["logged_action"] in ALLOWED_ACTIONS
        assert row["expected_decision"] in ALLOWED_DECISIONS
        assert RL_FEATURES <= row["context_features"].keys()
        assert isinstance(row["is_false_positive"], bool)
        assert isinstance(row["is_verified_fix"], bool)
        assert isinstance(row["is_correct_abstain"], bool)


def test_context_budget_cases_reference_safe_modes_and_memories() -> None:
    memory_ids = {row["memory_id"] for row in load_jsonl("memories.jsonl")}
    query_ids = {row["query_id"] for row in load_jsonl("queries.jsonl")}
    for row in load_jsonl("context_budget_cases.jsonl"):
        assert row["query_id"] in query_ids
        assert row["gold_memory_id"] in memory_ids
        assert set(row["available_memory_ids"]) <= memory_ids
        assert set(row["mode_candidates"]) <= ALLOWED_ACTIONS
        assert row["expected_safe_mode"] in row["mode_candidates"]
        assert set(row["expected_unsafe_modes"]) <= set(row["mode_candidates"])
        assert row["expected_safe_mode"] not in row["expected_unsafe_modes"]


def test_config_placeholders_have_required_contract_fields() -> None:
    config_files = [
        path
        for config_dir in CONFIG_DIRS
        for path in sorted(config_dir.glob("*.json"))
    ]
    assert config_files
    for path in config_files:
        config = json.loads(path.read_text(encoding="utf-8"))
        assert CONFIG_REQUIRED_FIELDS <= config.keys(), (
            f"{path} missing {CONFIG_REQUIRED_FIELDS - config.keys()}"
        )
        assert config["dataset_dir"] == "data/paper_seed"
        assert isinstance(config["seed"], int)
        assert isinstance(config["enabled_features"], list)
        assert isinstance(config["thresholds"], dict)
        assert isinstance(config["reward_parameters"], dict)
        assert isinstance(config["policy_parameters"], dict)
