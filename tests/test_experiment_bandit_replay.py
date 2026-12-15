from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from experiments.run_bandit_replay import (
    BANDIT_POLICIES,
    LEARNING_CURVE_FIELDS,
    evaluate_bandit_replay,
    parse_seeds,
    write_bandit_replay_outputs,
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
    for method in BANDIT_POLICIES:
        payload = dict(base)
        payload["method_name"] = method
        payload["policy_parameters"] = dict(base["policy_parameters"])
        _write_json(config_dir / f"{method}.json", payload)
    return config_dir


def test_parse_seeds_is_shared_with_algorithm_comparison() -> None:
    assert parse_seeds("0,1") == [0, 1]


def test_bandit_replay_builds_learning_curve_and_outputs(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)
    config_dir = _sample_config_dir(tmp_path)

    results = evaluate_bandit_replay(data_dir, config_dir, seeds=[0, 1])

    assert results["policies"] == list(BANDIT_POLICIES)
    assert results["episode_count"] == 3
    learning_curve = results["learning_curve"]
    assert len(learning_curve) == len(BANDIT_POLICIES) * 2 * 3
    assert set(LEARNING_CURVE_FIELDS) == set(learning_curve[0].keys())
    assert any(row["false_positive_seen"] for row in learning_curve)
    assert any(row["abstain_selected"] for row in learning_curve)

    oracle_rows = [row for row in learning_curve if row["policy_name"] == "oracle_upper_bound"]
    assert oracle_rows
    assert all(float(row["regret_proxy_vs_oracle"]) == 0.0 for row in oracle_rows)
    assert len(results["learning_curve_ci"]) == len(BANDIT_POLICIES) * 3 * 7
    assert "full_rscb_mc_oracle_gap" in results["diagnostics"]

    output_dir = tmp_path / "reports" / "paper"
    write_bandit_replay_outputs(results, output_dir)

    expected_outputs = {
        "bandit_replay_results.csv",
        "bandit_replay_results.json",
        "bandit_replay_results.md",
        "bandit_learning_curve.csv",
        "bandit_learning_curve_ci.csv",
        "stage_11_bandit_replay_learning_curve.md",
    }
    assert expected_outputs == {path.name for path in output_dir.iterdir()}

    with (output_dir / "bandit_learning_curve.csv").open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == list(LEARNING_CURVE_FIELDS)
        rows = list(reader)
    assert len(rows) == len(learning_curve)

    payload = json.loads((output_dir / "bandit_replay_results.json").read_text(encoding="utf-8"))
    assert payload["episode_count"] == 3
    assert payload["rolling_window"] == 10
    report = (output_dir / "bandit_replay_results.md").read_text(encoding="utf-8")
    assert "False-positive adaptation" in report
    assert "Offline replay limitation" in report
