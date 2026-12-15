from __future__ import annotations

from dataclasses import dataclass
from math import exp, log

import pytest

from codex_issue_memory.rl.retrieval_adapter import (
    build_available_actions,
    candidates_to_action_payload,
    candidates_to_context,
    compute_score_margin,
    estimate_candidate_entropy,
    estimate_token_cost,
    safe_extract_candidate_id,
    safe_extract_candidate_score,
    safe_extract_entity_match_ratio,
    safe_extract_failure_family,
    safe_extract_gold_compatibility,
    safe_extract_textual_resolution,
)
from codex_issue_memory.retrieval.ranker import RankedCandidate


@dataclass(slots=True)
class ObjectCandidate:
    memory_id: str
    textual_resolution: str
    score: float
    failure_family: str = "python/import"
    entity_match_ratio: float = 0.0
    gold_compatibility: float = 0.0


def test_empty_candidate_safely_creates_context() -> None:
    context = candidates_to_context([])
    payload = candidates_to_action_payload([])

    assert context.candidate_count == 0.0
    assert context.top1_score == 0.0
    assert context.score_margin == 0.0
    assert context.candidate_entropy == 0.0
    assert context.estimated_token_cost == 0.0
    assert context.estimated_latency_ms == 0.0
    assert payload["available_actions"] == ["no_memory", "abstain", "ask_feedback"]
    assert payload["candidate_ids"] == []
    assert payload["action_payloads"]["top1_resolution"] == ""


def test_candidate_list_converts_to_rl_context() -> None:
    candidates = [
        {
            "memory_id": "m1",
            "textual_resolution": "Reset the lock file and rerun the migration.",
            "score": 0.91,
            "failure_family": "sqlite/lock",
            "entity_match_ratio": 0.80,
        },
        {
            "memory_id": "m2",
            "textual_resolution": "Verify the schema version before retrying.",
            "score": 0.64,
            "failure_family": "sqlite/lock",
            "entity_match_ratio": 0.35,
        },
        {
            "memory_id": "m3",
            "textual_resolution": "Confirm PYTHONPATH includes src before pytest.",
            "score": 0.42,
            "failure_family": "python/import",
            "entity_match_ratio": 0.10,
        },
    ]

    context = candidates_to_context(candidates, token_budget_remaining=256.0)

    assert context.candidate_count == 3.0
    assert context.top1_score == pytest.approx(0.91)
    assert context.top2_score == pytest.approx(0.64)
    assert context.score_margin == pytest.approx(0.27)
    assert context.family_confidence == pytest.approx(2 / 3)
    assert context.entity_match_ratio == pytest.approx(0.80)
    assert context.estimated_token_cost > 0.0
    assert context.estimated_latency_ms > 0.0
    assert context.token_budget_remaining == pytest.approx(256.0)


def test_available_actions_follow_prompt_rules() -> None:
    assert build_available_actions([]) == ["no_memory", "abstain", "ask_feedback"]

    one_candidate = [{"memory_id": "m1", "textual_resolution": "fix", "score": 0.9}]
    assert build_available_actions(one_candidate) == [
        "top1_resolution",
        "high_precision_retrieval",
        "no_memory",
        "abstain",
        "ask_feedback",
    ]

    scoreless_candidate = [{"memory_id": "m0", "textual_resolution": "fix"}]
    assert build_available_actions(scoreless_candidate, top1_score=0.7, score_margin=0.2) == [
        "top1_resolution",
        "high_precision_retrieval",
        "no_memory",
        "abstain",
        "ask_feedback",
    ]

    three_candidates = [
        {"memory_id": "m1", "textual_resolution": "fix", "score": 0.9},
        {"memory_id": "m2", "textual_resolution": "fallback", "score": 0.6},
        {"memory_id": "m3", "textual_resolution": "alternative", "score": 0.4},
    ]
    assert build_available_actions(three_candidates) == [
        "top1_resolution",
        "top3_summary",
        "high_precision_retrieval",
        "high_recall_retrieval",
        "no_memory",
        "abstain",
        "ask_feedback",
    ]


def test_entropy_is_deterministic() -> None:
    candidates = [{"score": 2.0}, {"score": 1.0}, {"score": 0.0}]
    observed = estimate_candidate_entropy(candidates)
    repeated = estimate_candidate_entropy(candidates)
    weights = [exp(0.0), exp(-1.0), exp(-2.0)]
    total = sum(weights)
    expected = -sum((weight / total) * log(weight / total) for weight in weights) / log(3.0)

    assert observed == pytest.approx(expected)
    assert repeated == pytest.approx(expected)


def test_token_estimate_positive() -> None:
    assert estimate_token_cost("Reset the lock file and rerun the migration.") > 0.0


def test_dict_and_object_candidate_formats_supported() -> None:
    object_candidate = ObjectCandidate(
        memory_id="o1",
        textual_resolution="Export PYTHONPATH to include src before running pytest.",
        score=0.88,
        failure_family="python/import",
        entity_match_ratio=0.75,
        gold_compatibility=0.5,
    )
    ranked_candidate = RankedCandidate(
        candidate={
            "id": "d1",
            "canonical_fix": "Recreate the venv when the interpreter path is stale.",
            "error_family": "python/venv",
            "best_variant": {"canonical_fix": "Use the best-variant canonical fix."},
        },
        score=0.51,
        features={"entity_match_score": 0.25},
        reasons=["dense-retrieval"],
    )

    payload = candidates_to_action_payload([ranked_candidate, object_candidate])

    assert safe_extract_candidate_id(object_candidate) == "o1"
    assert safe_extract_candidate_score(object_candidate) == pytest.approx(0.88)
    assert safe_extract_textual_resolution(object_candidate).startswith("Export PYTHONPATH")
    assert safe_extract_failure_family(object_candidate) == "python/import"
    assert safe_extract_entity_match_ratio(object_candidate) == pytest.approx(0.75)
    assert safe_extract_gold_compatibility(object_candidate) == pytest.approx(0.5)

    assert safe_extract_candidate_id(ranked_candidate) == "d1"
    assert safe_extract_candidate_score(ranked_candidate) == pytest.approx(0.51)
    assert safe_extract_textual_resolution(ranked_candidate) == "Use the best-variant canonical fix."
    assert safe_extract_failure_family(ranked_candidate) == "python/venv"
    assert safe_extract_entity_match_ratio(ranked_candidate) == pytest.approx(0.25)
    assert safe_extract_gold_compatibility(ranked_candidate) == pytest.approx(0.0)

    assert payload["candidate_ids"] == ["o1", "d1"]
    assert payload["available_actions"] == [
        "top1_resolution",
        "high_precision_retrieval",
        "high_recall_retrieval",
        "no_memory",
        "abstain",
        "ask_feedback",
    ]
    assert payload["action_payloads"]["top1_resolution"].startswith("Export PYTHONPATH")
    assert payload["action_payloads"]["high_recall_retrieval"].startswith("Broad memory evidence:")
    assert compute_score_margin(scores=[0.88, 0.51]) == pytest.approx(0.37)
