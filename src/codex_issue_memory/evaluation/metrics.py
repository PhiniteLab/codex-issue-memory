"""Deterministic evaluation metrics for retrieval, abstention, RL, and efficiency."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from typing import TypeAlias

RelevanceInput: TypeAlias = Mapping[object, float] | Collection[object]


def _safe_mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return math.fsum(values) / len(values)


def _safe_rate(numerator: float, denominator: float) -> float:
    if denominator <= 0.0:
        return 0.0
    return numerator / denominator


def _to_relevance_map(relevance: RelevanceInput) -> dict[object, float]:
    if isinstance(relevance, Mapping):
        return {key: float(value) for key, value in relevance.items() if float(value) > 0.0}
    return {item: 1.0 for item in relevance}


def recall_at_k(
    ranked_lists: Sequence[Sequence[object]],
    relevant_items: Sequence[RelevanceInput],
    k: int,
) -> float:
    """Average recall@k across queries.

    For each query, recall is the fraction of relevant items recovered in the
    first ``k`` ranked results. Empty inputs and empty relevance sets are safe
    and contribute ``0.0``.
    """

    if k <= 0 or not ranked_lists or not relevant_items:
        return 0.0

    recalls: list[float] = []
    for ranked, relevant in zip(ranked_lists, relevant_items):
        relevance_map = _to_relevance_map(relevant)
        if not relevance_map:
            recalls.append(0.0)
            continue
        top_k = set(ranked[:k])
        hits = sum(1.0 for item in relevance_map if item in top_k)
        recalls.append(_safe_rate(hits, float(len(relevance_map))))
    return _safe_mean(recalls)


def top1_accuracy(
    ranked_lists: Sequence[Sequence[object]],
    relevant_items: Sequence[RelevanceInput],
) -> float:
    """Return the fraction of queries whose first prediction is relevant."""

    if not ranked_lists or not relevant_items:
        return 0.0

    scores: list[float] = []
    for ranked, relevant in zip(ranked_lists, relevant_items):
        relevance_map = _to_relevance_map(relevant)
        predicted = ranked[0] if ranked else None
        scores.append(1.0 if predicted in relevance_map else 0.0)
    return _safe_mean(scores)


def mean_reciprocal_rank(
    ranked_lists: Sequence[Sequence[object]],
    relevant_items: Sequence[RelevanceInput],
) -> float:
    """Return mean reciprocal rank across queries."""

    if not ranked_lists or not relevant_items:
        return 0.0

    reciprocal_ranks: list[float] = []
    for ranked, relevant in zip(ranked_lists, relevant_items):
        relevance_map = _to_relevance_map(relevant)
        reciprocal_rank = 0.0
        for index, item in enumerate(ranked, start=1):
            if item in relevance_map:
                reciprocal_rank = 1.0 / float(index)
                break
        reciprocal_ranks.append(reciprocal_rank)
    return _safe_mean(reciprocal_ranks)


def _dcg(ranked: Sequence[object], relevance_map: Mapping[object, float], k: int) -> float:
    score = 0.0
    for index, item in enumerate(ranked[:k], start=1):
        gain = float(relevance_map.get(item, 0.0))
        if gain <= 0.0:
            continue
        score += gain / math.log2(index + 1.0)
    return score


def ndcg_at_k(
    ranked_lists: Sequence[Sequence[object]],
    relevance_items: Sequence[RelevanceInput],
    k: int,
) -> float:
    """Return mean normalized discounted cumulative gain at ``k``."""

    if k <= 0 or not ranked_lists or not relevance_items:
        return 0.0

    ndcgs: list[float] = []
    for ranked, relevance in zip(ranked_lists, relevance_items):
        relevance_map = _to_relevance_map(relevance)
        if not relevance_map:
            ndcgs.append(0.0)
            continue
        actual = _dcg(ranked, relevance_map, k)
        ideal_items = [item for item, _ in sorted(relevance_map.items(), key=lambda pair: (-pair[1], str(pair[0])))]
        ideal = _dcg(ideal_items, relevance_map, k)
        ndcgs.append(_safe_rate(actual, ideal))
    return _safe_mean(ndcgs)


def coverage(answered: Sequence[bool]) -> float:
    """Return the answered fraction (1 - abstention rate)."""

    if not answered:
        return 0.0
    answered_count = sum(1.0 for value in answered if bool(value))
    return _safe_rate(answered_count, float(len(answered)))


def risk(errors: Sequence[bool], answered: Sequence[bool]) -> float:
    """Return error rate conditioned on answered predictions."""

    answered_count = sum(1.0 for value in answered if bool(value))
    if answered_count == 0.0:
        return 0.0
    error_count = sum(1.0 for is_error, did_answer in zip(errors, answered) if bool(is_error) and bool(did_answer))
    return _safe_rate(error_count, answered_count)


def correct_abstention_rate(abstained: Sequence[bool], should_abstain: Sequence[bool]) -> float:
    """Return the fraction of total examples with a correct abstention."""

    total = min(len(abstained), len(should_abstain))
    if total == 0:
        return 0.0
    correct = sum(1.0 for did_abstain, expected in zip(abstained, should_abstain) if bool(did_abstain) and bool(expected))
    return _safe_rate(correct, float(total))


def wrong_abstention_rate(abstained: Sequence[bool], should_answer: Sequence[bool]) -> float:
    """Return the fraction of total examples with an unnecessary abstention."""

    total = min(len(abstained), len(should_answer))
    if total == 0:
        return 0.0
    wrong = sum(1.0 for did_abstain, expected_answer in zip(abstained, should_answer) if bool(did_abstain) and bool(expected_answer))
    return _safe_rate(wrong, float(total))


def false_positive_rate(false_positives: Sequence[bool]) -> float:
    """Return the fraction of examples marked as false positives."""

    if not false_positives:
        return 0.0
    positives = sum(1.0 for value in false_positives if bool(value))
    return _safe_rate(positives, float(len(false_positives)))


def unsafe_injection_rate(unsafe_injections: Sequence[bool]) -> float:
    """Return the fraction of unsafe or injected outputs."""

    return false_positive_rate(unsafe_injections)


def average_reward(rewards: Sequence[float]) -> float:
    """Return average reward or 0.0 for empty input."""

    return _safe_mean([float(value) for value in rewards])


def cumulative_reward(rewards: Sequence[float]) -> float:
    """Return cumulative reward or 0.0 for empty input."""

    if not rewards:
        return 0.0
    return math.fsum(float(value) for value in rewards)


def verified_reuse_rate(verified_flags: Sequence[bool]) -> float:
    """Return the verified reuse fraction."""

    return coverage(verified_flags)


def accepted_rate(accepted_flags: Sequence[bool]) -> float:
    """Return the accepted-action fraction."""

    return coverage(accepted_flags)


def abstention_rate(abstained: Sequence[bool]) -> float:
    """Return the abstained fraction."""

    return false_positive_rate(abstained)


def regret_proxy_vs_oracle(
    rewards_or_cumulative: Sequence[float] | float,
    oracle_rewards_or_cumulative: Sequence[float] | float,
) -> float:
    """Return oracle cumulative reward minus policy cumulative reward."""

    policy_total = (
        cumulative_reward(rewards_or_cumulative)
        if not isinstance(rewards_or_cumulative, (int, float))
        else float(rewards_or_cumulative)
    )
    oracle_total = (
        cumulative_reward(oracle_rewards_or_cumulative)
        if not isinstance(oracle_rewards_or_cumulative, (int, float))
        else float(oracle_rewards_or_cumulative)
    )
    return oracle_total - policy_total


def risk_adjusted_utility(
    rewards_or_average: Sequence[float] | float,
    false_positive_flags_or_rate: Sequence[bool] | float,
    token_costs_or_mean: Sequence[float] | float,
    *,
    false_positive_weight: float = 2.0,
    token_cost_weight: float = 0.1,
) -> float:
    """Return reward penalized by false positives and token cost."""

    mean_reward = average_reward(rewards_or_average) if not isinstance(rewards_or_average, (int, float)) else float(rewards_or_average)
    fp_rate = (
        false_positive_rate(false_positive_flags_or_rate)
        if not isinstance(false_positive_flags_or_rate, (int, float))
        else float(false_positive_flags_or_rate)
    )
    mean_cost = mean_token_cost(token_costs_or_mean) if not isinstance(token_costs_or_mean, (int, float)) else float(token_costs_or_mean)
    return mean_reward - float(false_positive_weight) * fp_rate - float(token_cost_weight) * mean_cost


def mean_latency_ms(latencies_ms: Sequence[float]) -> float:
    """Return mean latency in milliseconds."""

    return _safe_mean([float(value) for value in latencies_ms])


def p50_latency_ms(latencies_ms: Sequence[float]) -> float:
    """Return the 50th percentile latency."""

    return _percentile(latencies_ms, 0.50)


def p95_latency_ms(latencies_ms: Sequence[float]) -> float:
    """Return the 95th percentile latency."""

    return _percentile(latencies_ms, 0.95)


def mean_token_cost(token_costs: Sequence[float]) -> float:
    """Return mean token cost."""

    return _safe_mean([float(value) for value in token_costs])


def _percentile(values: Sequence[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    position = quantile * (len(ordered) - 1)
    lower_index = int(math.floor(position))
    upper_index = int(math.ceil(position))
    lower = ordered[lower_index]
    upper = ordered[upper_index]
    if lower_index == upper_index:
        return lower
    fraction = position - lower_index
    return lower + (upper - lower) * fraction


__all__ = [
    "abstention_rate",
    "accepted_rate",
    "average_reward",
    "correct_abstention_rate",
    "coverage",
    "cumulative_reward",
    "false_positive_rate",
    "mean_latency_ms",
    "mean_reciprocal_rank",
    "mean_token_cost",
    "ndcg_at_k",
    "p50_latency_ms",
    "p95_latency_ms",
    "recall_at_k",
    "regret_proxy_vs_oracle",
    "risk",
    "risk_adjusted_utility",
    "top1_accuracy",
    "unsafe_injection_rate",
    "verified_reuse_rate",
    "wrong_abstention_rate",
]
