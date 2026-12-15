from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from experiments.run_reward_sensitivity import (
    FALSE_POSITIVE_PENALTIES,
    POLICIES,
    RESULT_FIELDS,
    compute_sensitivity_reward,
    evaluate_reward_sensitivity,
    parse_seeds,
    reward_design_grid,
    write_reward_sensitivity_outputs,
)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def _context(**overrides: float) -> dict[str, float]:
    context = {
        "top1_score": 0.86,
        "top2_score": 0.62,
        "score_margin": 0.24,
        "candidate_entropy": 0.3,
        "candidate_count": 3.0,
        "family_confidence": 0.75,
        "entity_match_ratio": 0.7,
        "command_signature_match": 1.0,
        "path_signature_match": 1.0,
        "stack_signature_match": 1.0,
        "session_rejection_count": 0.0,
        "historical_acceptance_rate": 0.7,
        "historical_false_positive_rate": 0.05,
        "estimated_latency_ms": 30.0,
        "estimated_token_cost": 100.0,
        "token_budget_remaining": 2000.0,
    }
    context.update(overrides)
    return context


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
                "context_features": _context(),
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
                "context_features": _context(
                    top1_score=0.42,
                    top2_score=0.4,
                    score_margin=0.02,
                    candidate_entropy=0.9,
                    historical_false_positive_rate=0.4,
                ),
            },
            {
                "event_id": "e3",
                "query_id": "q3",
                "candidate_memory_id": "m3",
                "expected_decision": "abstain",
                "feedback_type": "false_positive",
                "is_verified_fix": False,
                "is_false_positive": True,
                "is_correct_abstain": False,
                "logged_action": "top1_resolution",
                "available_actions": actions,
                "latency_ms": 45,
                "token_cost": 160,
                "context_features": _context(
                    top1_score=0.91,
                    top2_score=0.88,
                    score_margin=0.03,
                    candidate_entropy=0.8,
                    historical_false_positive_rate=0.5,
                ),
            },
        ],
    )
    return data_dir


def _sample_config_dir(tmp_path: Path) -> Path:
    config_dir = tmp_path / "configs" / "rl"
    base = {
        "method_name": "reward_default",
        "policy_parameters": {
            "abstention_enabled": True,
            "epsilon": 0.0,
            "alpha": 0.5,
            "exploration": 0.0,
            "rho": 0.5,
            "mu": 2.0,
        },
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
    for method in POLICIES:
        payload = dict(base)
        payload["method_name"] = method
        payload["policy_parameters"] = dict(base["policy_parameters"])
        if method == "full_rscb_mc":
            payload["policy_parameters"]["mu"] = 2.5
        _write_json(config_dir / f"{method}.json", payload)
    return config_dir


def test_reward_design_grid_matches_requested_sweep() -> None:
    designs = reward_design_grid()

    assert len(designs) == 4 * 3 * 3 * 3
    assert {design.false_positive_penalty for design in designs} == set(FALSE_POSITIVE_PENALTIES)
    stress_design = next(design for design in designs if design.false_positive_penalty == -1.0 and design.accepted_reward == 1.0)
    reward = compute_sensitivity_reward("false_positive", latency_cost=0.0, token_cost=0.0, design=stress_design)
    assert reward.false_positive_penalty == -1.0
    assert reward.total_reward == -1.0


def test_parse_seeds_uses_shared_algorithm_parser() -> None:
    assert parse_seeds("0,1") == [0, 1]


def test_reward_sensitivity_outputs_requested_artifacts(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)
    config_dir = _sample_config_dir(tmp_path)

    results = evaluate_reward_sensitivity(data_dir, config_dir, seeds=[0, 1])

    assert results["policies"] == list(POLICIES)
    assert results["episode_count"] == 3
    assert results["sweep"]["config_count"] == 108
    assert len(results["results"]) == 108 * len(POLICIES)
    assert len(results["by_seed"]) == 108 * len(POLICIES) * 2
    assert len(results["fp_penalty_trend"]) == len(FALSE_POSITIVE_PENALTIES)
    best = results["diagnostics"]["best_config"]
    assert best["policy_name"] in POLICIES
    assert "risk_adjusted_utility" in best

    output_dir = tmp_path / "reports" / "paper"
    write_reward_sensitivity_outputs(results, output_dir)

    expected_outputs = {
        "reward_sensitivity.csv",
        "reward_sensitivity.json",
        "reward_sensitivity.md",
        "stage_12_reward_sensitivity.md",
    }
    assert expected_outputs == {path.name for path in output_dir.iterdir()}

    with (output_dir / "reward_sensitivity.csv").open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == list(RESULT_FIELDS)
        rows = list(reader)
    assert len(rows) == len(results["results"])

    payload = json.loads((output_dir / "reward_sensitivity.json").read_text(encoding="utf-8"))
    assert payload["sweep"]["config_count"] == 108
    assert payload["diagnostics"]["best_config"]["config_id"]

    report = (output_dir / "reward_sensitivity.md").read_text(encoding="utf-8")
    assert "Best config" in report
    assert "FP penalty trend" in report
    assert "Safety/performance trade-off" in report
    assert "Reward design limitation" in report

    stage_report = (output_dir / "stage_12_reward_sensitivity.md").read_text(encoding="utf-8")
    assert "Stage 12" in stage_report
    assert "Risk-adjusted utility" in stage_report
