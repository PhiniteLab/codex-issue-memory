from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from experiments.run_algorithm_comparison import (
    METHODS,
    ReplayEpisode,
    compute_episode_metrics,
    derive_feedback_type,
    evaluate_algorithm_comparison,
    parse_seeds,
    write_algorithm_comparison_outputs,
)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def _sample_data_dir(tmp_path: Path) -> Path:
    data_dir = tmp_path / "paper_seed"
    actions = [
        "no_memory",
        "top1_resolution",
        "top3_summary",
        "high_precision_retrieval",
        "high_recall_retrieval",
        "abstain",
        "ask_feedback",
    ]
    _write_jsonl(
        data_dir / "feedback_replay.jsonl",
        [
            {
                "event_id": "e1",
                "query_id": "q1",
                "candidate_memory_id": "m1",
                "expected_decision": "match",
                "feedback_type": "fix_verified",
                "is_verified_fix": True,
                "is_false_positive": False,
                "is_correct_abstain": False,
                "logged_action": "top1_resolution",
                "available_actions": actions,
                "latency_ms": 30,
                "token_cost": 100,
                "context_features": {
                    "top1_score": 0.9,
                    "top2_score": 0.7,
                    "score_margin": 0.2,
                    "candidate_count": 3,
                    "candidate_entropy": 0.3,
                    "family_confidence": 0.8,
                    "entity_match_ratio": 0.7,
                    "command_signature_match": 1,
                    "path_signature_match": 1,
                    "stack_signature_match": 1,
                    "historical_acceptance_rate": 0.7,
                    "historical_false_positive_rate": 0.05,
                    "estimated_latency_ms": 30,
                    "estimated_token_cost": 100,
                    "token_budget_remaining": 2000,
                },
            },
            {
                "event_id": "e2",
                "query_id": "q2",
                "candidate_memory_id": "m2",
                "expected_decision": "abstain",
                "feedback_type": "correct_abstain",
                "is_verified_fix": False,
                "is_false_positive": False,
                "is_correct_abstain": True,
                "logged_action": "abstain",
                "available_actions": actions,
                "latency_ms": 12,
                "token_cost": 20,
                "context_features": {
                    "top1_score": 0.42,
                    "top2_score": 0.4,
                    "score_margin": 0.02,
                    "candidate_count": 2,
                    "candidate_entropy": 0.9,
                    "family_confidence": 0.2,
                    "entity_match_ratio": 0.2,
                    "historical_false_positive_rate": 0.4,
                    "estimated_latency_ms": 12,
                    "estimated_token_cost": 20,
                    "token_budget_remaining": 2000,
                },
            },
        ],
    )
    return data_dir


def _sample_config_dir(tmp_path: Path) -> Path:
    config_dir = tmp_path / "configs" / "rl"
    base = {
        "method_name": "reward_default",
        "policy_parameters": {"abstention_enabled": True, "epsilon": 0.0, "alpha": 0.5},
        "reward_parameters": {
            "alpha": 2.0,
            "beta": 1.0,
            "gamma": 4.0,
            "delta": 1.0,
            "kappa": 0.5,
            "eta": 0.001,
            "lambda_token": 0.01,
        },
        "thresholds": {"match_score": 0.75, "min_score_margin": 0.1},
    }
    _write_json(config_dir / "reward_default.json", base)
    for method in ("epsilon_greedy", "ucb1", "thompson", "linucb", "risk_sensitive_thompson", "full_rscb_mc"):
        payload = dict(base)
        payload["method_name"] = method
        payload["policy_parameters"] = dict(base["policy_parameters"])
        _write_json(config_dir / f"{method}.json", payload)
    return config_dir


def test_parse_seeds_supports_comma_list() -> None:
    assert parse_seeds("0,1,2") == [0, 1, 2]


def test_derive_feedback_type_is_action_conditioned() -> None:
    event = {"expected_decision": "abstain", "feedback_type": "correct_abstain", "metadata": {"is_false_positive": False}}

    assert derive_feedback_type("abstain", event) == "correct_abstain"
    assert derive_feedback_type("no_memory", event) == "correct_abstain"
    assert derive_feedback_type("ask_feedback", event) == "correct_abstain"
    assert derive_feedback_type("top1_resolution", event) == "false_positive"

    match_event = {"expected_decision": "match", "feedback_type": "candidate_accepted"}
    assert derive_feedback_type("no_memory", match_event) == "wrong_abstain"
    assert derive_feedback_type("ask_feedback", match_event) == "wrong_abstain"


def test_success_metrics_distinguish_safe_and_correct_abstention() -> None:
    episodes = [
        ReplayEpisode(
            event_id="accepted",
            policy_name="p",
            seed=0,
            selected_action="top1_resolution",
            logged_action="top1_resolution",
            feedback_type="fix_verified",
            derived_feedback_type="fix_verified",
            expected_decision="match",
            latency_ms=1.0,
            token_cost=1.0,
            total_reward=1.0,
            is_verified_fix=True,
            is_accepted=True,
            is_false_positive=False,
            is_abstention=False,
            is_safe_abstention=False,
            is_correct_abstention=False,
            is_wrong_abstention=False,
            decision_reason="test",
            decision_score=1.0,
        ),
        ReplayEpisode(
            event_id="avoided_false_positive",
            policy_name="p",
            seed=0,
            selected_action="abstain",
            logged_action="top1_resolution",
            feedback_type="false_positive",
            derived_feedback_type="correct_abstain",
            expected_decision="match",
            latency_ms=1.0,
            token_cost=1.0,
            total_reward=1.0,
            is_verified_fix=False,
            is_accepted=False,
            is_false_positive=False,
            is_abstention=True,
            is_safe_abstention=True,
            is_correct_abstention=False,
            is_wrong_abstention=False,
            decision_reason="test",
            decision_score=1.0,
        ),
        ReplayEpisode(
            event_id="explicit_abstain",
            policy_name="p",
            seed=0,
            selected_action="abstain",
            logged_action="abstain",
            feedback_type="correct_abstain",
            derived_feedback_type="correct_abstain",
            expected_decision="abstain",
            latency_ms=1.0,
            token_cost=1.0,
            total_reward=1.0,
            is_verified_fix=False,
            is_accepted=False,
            is_false_positive=False,
            is_abstention=True,
            is_safe_abstention=True,
            is_correct_abstention=True,
            is_wrong_abstention=False,
            decision_reason="test",
            decision_score=1.0,
        ),
    ]

    metrics = compute_episode_metrics(episodes)

    assert metrics["success_count"] == 3.0
    assert metrics["safe_abstention_count"] == 2.0
    assert metrics["safe_abstention_rate"] == 2.0 / 3.0
    assert metrics["correct_abstention_count"] == 1.0
    assert metrics["correct_abstention_rate"] == 1.0 / 3.0


def test_algorithm_comparison_writes_requested_outputs(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)
    config_dir = _sample_config_dir(tmp_path)

    comparison = evaluate_algorithm_comparison(data_dir, config_dir, seeds=[0, 1])

    assert comparison["methods"] == list(METHODS)
    assert comparison["episode_count"] == 2
    assert len(comparison["results"]) == len(METHODS)
    assert len(comparison["by_seed_rows"]) == len(METHODS) * 2
    full_rscb_row = next(row for row in comparison["results"] if row["method"] == "full_rscb_mc")
    assert "success_count" in full_rscb_row
    assert "success_rate" in full_rscb_row
    diagnostics = comparison["diagnostics"]
    assert isinstance(diagnostics["false_positive_acceptance_criterion_met"], bool)
    assert diagnostics["case_success_summary"]["full_rscb_mc"]["total_episode_count"] == 4.0
    assert diagnostics["false_positive_acceptance_criterion_met"] is True
    assert (
        diagnostics["full_rscb_mc_false_positive_rate"]
        <= diagnostics["thompson_false_positive_rate"]
    )

    output_dir = tmp_path / "reports" / "paper"
    write_algorithm_comparison_outputs(comparison, output_dir)

    assert (output_dir / "algorithm_comparison_results.csv").exists()
    assert (output_dir / "algorithm_comparison_results.json").exists()
    assert (output_dir / "algorithm_comparison_results.md").exists()
    assert (output_dir / "algorithm_comparison_by_seed.csv").exists()
    assert (output_dir / "algorithm_comparison_ci.csv").exists()
    assert (output_dir / "stage_10_algorithm_comparison.md").exists()
    report = (output_dir / "algorithm_comparison_results.md").read_text(encoding="utf-8")
    assert "Oracle gap" in report
    assert "RSCB-MC vs Thompson" in report
    assert "Case success counts" in report
    assert "Offline replay limitation" in report
