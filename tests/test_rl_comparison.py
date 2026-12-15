from __future__ import annotations

import pytest

from codex_issue_memory.rl.comparison import (
    build_policy_by_name,
    compare_policies,
    list_supported_policies,
)
from codex_issue_memory.rl.rewards import default_reward_config


def _events() -> list[dict[str, object]]:
    return [
        {
            "event_id": "c1",
            "context_features": {
                "top1_score": 0.95,
                "top2_score": 0.2,
                "score_margin": 0.75,
                "candidate_count": 1,
                "historical_false_positive_rate": 0.01,
                "estimated_latency_ms": 20,
                "estimated_token_cost": 12,
            },
            "available_actions": ["top1_resolution", "high_precision_retrieval", "abstain", "no_memory"],
            "feedback_type": "fix_verified",
            "latency_ms": 20,
            "token_cost": 12,
            "expected_decision": "top1_resolution",
            "candidate_memory_id": "gold-1",
        },
        {
            "event_id": "c2",
            "context_features": {
                "top1_score": 0.3,
                "top2_score": 0.29,
                "score_margin": 0.01,
                "candidate_count": 2,
                "historical_false_positive_rate": 0.4,
                "estimated_latency_ms": 8,
                "estimated_token_cost": 3,
            },
            "available_actions": ["top1_resolution", "abstain", "ask_feedback", "no_memory"],
            "feedback_type": "correct_abstain",
            "latency_ms": 8,
            "token_cost": 3,
            "expected_decision": "abstain",
        },
    ]


def test_all_supported_policy_names_are_buildable() -> None:
    names = list_supported_policies()

    assert names == [
        "static_policy",
        "static_abstention",
        "epsilon_greedy",
        "ucb1",
        "thompson",
        "linucb",
        "risk_sensitive_thompson",
        "full_rscb_mc",
        "oracle_upper_bound",
    ]
    for name in names:
        policy = build_policy_by_name(name, {}, seed=7)
        assert hasattr(policy, "select_action")
        assert hasattr(policy, "update")
        assert hasattr(policy, "reset")


def test_risk_sensitive_policy_config_knobs_are_plumbed() -> None:
    policy = build_policy_by_name(
        "full_rscb_mc",
        {
            "policy_parameters": {
                "mu": 3.25,
                "context_weight": 0.8,
                "safety_risk_weight": 1.7,
                "abstention_bias": 0.9,
                "safety_margin_threshold": 0.04,
                "safety_fp_threshold": 0.12,
                "entropy_safety_threshold": 0.82,
                "entropy_fp_threshold": 0.16,
                "entropy_margin_threshold": 0.09,
                "learned_fp_risk_weight": 0.6,
                "learned_fp_similarity_threshold": 0.25,
                "contextual_model_weight": 0.31,
                "contextual_risk_model_weight": 0.41,
                "contextual_learning_rate": 0.03,
                "contextual_l2": 0.002,
                "contextual_reward_scale": 8.0,
                "theoretical_exploration_weight": 0.06,
                "risk_confidence_penalty_weight": 0.07,
                "rl_safety_bypass_enabled": True,
                "rl_trust_min_updates": 4,
                "rl_trust_value_threshold": 0.07,
                "rl_trust_risk_threshold": 0.33,
                "rl_trust_confidence_threshold": 0.44,
                "rl_trust_margin": -0.01,
            }
        },
        seed=7,
    )

    assert policy.to_dict()["mu"] == pytest.approx(3.25)
    assert policy.to_dict()["context_weight"] == pytest.approx(0.8)
    assert policy.to_dict()["safety_risk_weight"] == pytest.approx(1.7)
    assert policy.to_dict()["abstention_bias"] == pytest.approx(0.9)
    assert policy.to_dict()["safety_margin_threshold"] == pytest.approx(0.04)
    assert policy.to_dict()["safety_fp_threshold"] == pytest.approx(0.12)
    assert policy.to_dict()["entropy_safety_threshold"] == pytest.approx(0.82)
    assert policy.to_dict()["learned_fp_similarity_threshold"] == pytest.approx(0.25)
    assert policy.to_dict()["contextual_model_weight"] == pytest.approx(0.31)
    assert policy.to_dict()["contextual_risk_model_weight"] == pytest.approx(0.41)
    assert policy.to_dict()["contextual_learning_rate"] == pytest.approx(0.03)
    assert policy.to_dict()["contextual_l2"] == pytest.approx(0.002)
    assert policy.to_dict()["contextual_reward_scale"] == pytest.approx(8.0)
    assert policy.to_dict()["theoretical_exploration_weight"] == pytest.approx(0.06)
    assert policy.to_dict()["risk_confidence_penalty_weight"] == pytest.approx(0.07)
    assert policy.to_dict()["rl_safety_bypass_enabled"] is True
    assert policy.to_dict()["rl_trust_min_updates"] == 4
    assert policy.to_dict()["rl_trust_value_threshold"] == pytest.approx(0.07)
    assert policy.to_dict()["rl_trust_risk_threshold"] == pytest.approx(0.33)
    assert policy.to_dict()["rl_trust_confidence_threshold"] == pytest.approx(0.44)
    assert policy.to_dict()["rl_trust_margin"] == pytest.approx(-0.01)


def test_unknown_policy_name_fails_closed() -> None:
    with pytest.raises(ValueError, match="Unsupported policy"):
        build_policy_by_name("made_up", {}, seed=0)


def test_compare_policies_attaches_regret_and_oracle_limitation_note() -> None:
    names = ["static_policy", "epsilon_greedy", "oracle_upper_bound"]

    comparison = compare_policies(names, _events(), default_reward_config(), seeds=[11])

    assert comparison["policy_names"] == names
    assert "upper-bound proxy" in comparison["oracle_upper_bound_note"]
    oracle_metrics = comparison["results"]["oracle_upper_bound"][0]["metrics"]
    static_metrics = comparison["results"]["static_policy"][0]["metrics"]
    epsilon_metrics = comparison["results"]["epsilon_greedy"][0]["metrics"]

    assert oracle_metrics["regret_proxy_vs_oracle"] == pytest.approx(0.0)
    assert static_metrics["regret_proxy_vs_oracle"] == pytest.approx(
        oracle_metrics["cumulative_reward"] - static_metrics["cumulative_reward"]
    )
    assert epsilon_metrics["regret_proxy_vs_oracle"] == pytest.approx(
        oracle_metrics["cumulative_reward"] - epsilon_metrics["cumulative_reward"]
    )
    assert (
        oracle_metrics["cumulative_reward"] >= static_metrics["cumulative_reward"]
        or "upper-bound proxy" in comparison["oracle_upper_bound_note"]
    )


def test_compare_empty_events_safe() -> None:
    comparison = compare_policies(["static_policy", "oracle_upper_bound"], [], default_reward_config(), seeds=[0])

    assert comparison["results"]["static_policy"][0]["metrics"]["average_reward"] == 0.0
    assert comparison["results"]["oracle_upper_bound"][0]["metrics"]["average_reward"] == 0.0
