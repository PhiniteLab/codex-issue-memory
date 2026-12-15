from __future__ import annotations

import pytest

from codex_issue_memory.evaluation.metrics import (
    abstention_rate,
    accepted_rate,
    average_reward,
    correct_abstention_rate,
    coverage,
    cumulative_reward,
    false_positive_rate,
    mean_latency_ms,
    mean_reciprocal_rank,
    mean_token_cost,
    ndcg_at_k,
    p50_latency_ms,
    p95_latency_ms,
    recall_at_k,
    regret_proxy_vs_oracle,
    risk,
    risk_adjusted_utility,
    top1_accuracy,
    unsafe_injection_rate,
    verified_reuse_rate,
    wrong_abstention_rate,
)


def test_retrieval_metrics_are_deterministic_and_empty_safe() -> None:
    ranked = [["a", "b", "c"], ["d", "e"], []]
    relevant = [{"a", "z"}, {"x": 3.0, "d": 1.0}, set()]

    assert recall_at_k(ranked, relevant, 2) == pytest.approx((0.5 + 0.5 + 0.0) / 3.0)
    assert top1_accuracy(ranked, relevant) == pytest.approx(2.0 / 3.0)
    assert mean_reciprocal_rank(ranked, relevant) == pytest.approx((1.0 + 1.0 + 0.0) / 3.0)
    assert ndcg_at_k(ranked, relevant, 2) == pytest.approx((0.6131471927654584 + 0.27541155237618665 + 0.0) / 3.0)

    assert recall_at_k([], [], 5) == 0.0
    assert top1_accuracy([], []) == 0.0
    assert mean_reciprocal_rank([], []) == 0.0
    assert ndcg_at_k([], [], 5) == 0.0


def test_abstention_metrics_handle_empty_and_conditioning() -> None:
    answered = [True, False, True, True]
    errors = [False, False, True, False]
    abstained = [False, True, False, True]
    should_abstain = [False, True, False, False]
    should_answer = [True, False, True, True]

    assert coverage(answered) == pytest.approx(0.75)
    assert risk(errors, answered) == pytest.approx(1.0 / 3.0)
    assert correct_abstention_rate(abstained, should_abstain) == pytest.approx(0.25)
    assert wrong_abstention_rate(abstained, should_answer) == pytest.approx(0.25)
    assert false_positive_rate([False, True, False, False]) == pytest.approx(0.25)
    assert unsafe_injection_rate([False, True, True, False]) == pytest.approx(0.5)

    assert coverage([]) == 0.0
    assert risk([], []) == 0.0
    assert correct_abstention_rate([], []) == 0.0
    assert wrong_abstention_rate([], []) == 0.0


def test_rl_and_efficiency_metrics_handle_sequences_and_scalars() -> None:
    rewards = [2.5, 0.4, -4.5]
    false_positives = [False, False, True]
    token_costs = [10.0, 2.0, 18.0]
    latencies = [20.0, 10.0, 30.0, 40.0]

    assert cumulative_reward(rewards) == pytest.approx(-1.6)
    assert average_reward(rewards) == pytest.approx(-1.6 / 3.0)
    assert verified_reuse_rate([True, False, False]) == pytest.approx(1.0 / 3.0)
    assert accepted_rate([True, False, False]) == pytest.approx(1.0 / 3.0)
    assert abstention_rate([False, True, False]) == pytest.approx(1.0 / 3.0)
    assert regret_proxy_vs_oracle(rewards, 1.0) == pytest.approx(2.6)
    assert risk_adjusted_utility(rewards, false_positives, token_costs) == pytest.approx(
        (-1.6 / 3.0) - 2.0 * (1.0 / 3.0) - 0.1 * 10.0
    )
    assert risk_adjusted_utility(-1.6 / 3.0, 1.0 / 3.0, 10.0) == pytest.approx(
        (-1.6 / 3.0) - 2.0 * (1.0 / 3.0) - 0.1 * 10.0
    )
    assert mean_latency_ms(latencies) == pytest.approx(25.0)
    assert p50_latency_ms(latencies) == pytest.approx(25.0)
    assert p95_latency_ms(latencies) == pytest.approx(38.5)
    assert mean_token_cost(token_costs) == pytest.approx(10.0)

    assert cumulative_reward([]) == 0.0
    assert average_reward([]) == 0.0
    assert regret_proxy_vs_oracle([], []) == 0.0
    assert mean_latency_ms([]) == 0.0
    assert p50_latency_ms([]) == 0.0
    assert p95_latency_ms([]) == 0.0
    assert mean_token_cost([]) == 0.0
