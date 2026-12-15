from __future__ import annotations

import pytest

from codex_issue_memory.rl.off_policy_eval import (
    OFFLINE_LIMITATION_NOTE,
    attach_regret_proxy,
    evaluate_policy_results,
)


def test_empty_events_safe_metrics_are_zero() -> None:
    metrics = evaluate_policy_results([])

    assert all(value == 0.0 for value in metrics.values())
    assert "not a true counterfactual" in OFFLINE_LIMITATION_NOTE


def test_metrics_include_regret_proxy_and_risk_adjusted_utility() -> None:
    episodes = [
        {
            "selected_action": "top1_resolution",
            "feedback_type": "fix_verified",
            "latency_ms": 20.0,
            "token_cost": 10.0,
            "reward": {
                "verified_fix_reward": 2.0,
                "accepted_reward": 1.0,
                "false_positive_penalty": 0.0,
                "total_reward": 2.5,
            },
        },
        {
            "selected_action": "abstain",
            "feedback_type": "correct_abstain",
            "latency_ms": 10.0,
            "token_cost": 2.0,
            "reward": {
                "verified_fix_reward": 0.0,
                "accepted_reward": 0.0,
                "false_positive_penalty": 0.0,
                "total_reward": 0.4,
            },
        },
        {
            "selected_action": "high_recall_retrieval",
            "feedback_type": "false_positive",
            "latency_ms": 30.0,
            "token_cost": 18.0,
            "reward": {
                "verified_fix_reward": 0.0,
                "accepted_reward": 0.0,
                "false_positive_penalty": -4.0,
                "total_reward": -4.5,
            },
        },
    ]

    metrics = evaluate_policy_results(episodes, oracle_cumulative_reward=1.0)

    assert metrics["cumulative_reward"] == pytest.approx(-1.6)
    assert metrics["average_reward"] == pytest.approx(-1.6 / 3.0)
    assert metrics["verified_reuse_rate"] == pytest.approx(1.0 / 3.0)
    assert metrics["accepted_rate"] == pytest.approx(1.0 / 3.0)
    assert metrics["false_positive_rate"] == pytest.approx(1.0 / 3.0)
    assert metrics["abstention_rate"] == pytest.approx(1.0 / 3.0)
    assert metrics["correct_abstention_rate"] == pytest.approx(1.0 / 3.0)
    assert metrics["wrong_abstention_rate"] == 0.0
    assert metrics["mean_latency_ms"] == pytest.approx(20.0)
    assert metrics["mean_token_cost"] == pytest.approx(10.0)
    assert metrics["regret_proxy_vs_oracle"] == pytest.approx(2.6)
    assert metrics["risk_adjusted_utility"] == pytest.approx((-1.6 / 3.0) - 2.0 * (1.0 / 3.0) - 0.1 * 10.0)


def test_attach_regret_proxy_updates_only_regret() -> None:
    metrics = evaluate_policy_results([])
    metrics["cumulative_reward"] = 2.0

    updated = attach_regret_proxy(metrics, oracle_cumulative_reward=5.5)

    assert updated["regret_proxy_vs_oracle"] == pytest.approx(3.5)
    assert updated["cumulative_reward"] == pytest.approx(2.0)
