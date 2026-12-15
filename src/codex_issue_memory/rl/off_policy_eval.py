"""Offline replay metric aggregation for RSCB-MC policy comparisons.

These helpers summarize rewards observed during logged-feedback replay.  They do
not provide a true counterfactual guarantee: unless the replay log contains
valid action-conditional propensities and outcomes for every action, rewards are
logged-feedback proxies rather than unbiased off-policy estimates.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

METRIC_NAMES: tuple[str, ...] = (
    "average_reward",
    "cumulative_reward",
    "verified_reuse_rate",
    "accepted_rate",
    "false_positive_rate",
    "abstention_rate",
    "correct_abstention_rate",
    "wrong_abstention_rate",
    "mean_latency_ms",
    "mean_token_cost",
    "regret_proxy_vs_oracle",
    "risk_adjusted_utility",
)

OFFLINE_LIMITATION_NOTE = (
    "Logged-feedback replay is an offline proxy, not a true counterfactual "
    "guarantee; policy rewards reuse observed feedback labels unless the log "
    "contains action-conditional outcomes."
)


def _safe_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float, str)):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _safe_bool(value: object) -> bool:
    return bool(value) if isinstance(value, bool) else False


def _reward_total(episode: Mapping[str, Any]) -> float:
    reward = episode.get("reward")
    if isinstance(reward, Mapping):
        return _safe_float(reward.get("total_reward"))
    if isinstance(reward, (int, float, str)) and not isinstance(reward, bool):
        return _safe_float(reward)
    return _safe_float(episode.get("total_reward"))


def _feedback_type(episode: Mapping[str, Any]) -> str:
    return str(episode.get("feedback_type", ""))


def _selected_action(episode: Mapping[str, Any]) -> str:
    return str(episode.get("selected_action", episode.get("action_key", "")))


def evaluate_policy_results(
    episodes: Sequence[Mapping[str, Any]],
    *,
    oracle_cumulative_reward: float | None = None,
) -> dict[str, float]:
    """Return deterministic aggregate metrics for replayed policy episodes.

    Rates are normalized by total episode count so empty replays and policies
    with different abstention frequencies remain directly comparable.  The
    regret value is a proxy against a supplied oracle cumulative reward; when no
    oracle value is supplied it defaults to zero regret for the evaluated policy.
    """
    episode_count = len(episodes)
    if episode_count == 0:
        return {metric_name: 0.0 for metric_name in METRIC_NAMES}

    cumulative_reward = sum(_reward_total(episode) for episode in episodes)
    verified_reuse_count = 0
    accepted_count = 0
    false_positive_count = 0
    abstention_count = 0
    correct_abstention_count = 0
    wrong_abstention_count = 0
    latency_total = 0.0
    token_total = 0.0

    for episode in episodes:
        feedback_type = _feedback_type(episode)
        selected_action = _selected_action(episode)
        reward = episode.get("reward")
        reward_map = reward if isinstance(reward, Mapping) else {}

        is_verified = _safe_float(reward_map.get("verified_fix_reward")) > 0.0 or _safe_bool(
            episode.get("is_verified_fix")
        )
        is_accepted = _safe_float(reward_map.get("accepted_reward")) > 0.0 or feedback_type in {
            "fix_verified",
            "candidate_accepted",
        }
        is_false_positive = _safe_float(reward_map.get("false_positive_penalty")) < 0.0 or _safe_bool(
            episode.get("is_false_positive")
        )
        is_abstention = selected_action == "abstain"
        is_correct_abstention = is_abstention and feedback_type == "correct_abstain"
        is_wrong_abstention = is_abstention and feedback_type == "wrong_abstain"

        verified_reuse_count += 1 if is_verified else 0
        accepted_count += 1 if is_accepted else 0
        false_positive_count += 1 if is_false_positive else 0
        abstention_count += 1 if is_abstention else 0
        correct_abstention_count += 1 if is_correct_abstention else 0
        wrong_abstention_count += 1 if is_wrong_abstention else 0
        latency_total += _safe_float(episode.get("latency_ms"))
        token_total += _safe_float(episode.get("token_cost"))

    denominator = float(episode_count)
    average_reward = cumulative_reward / denominator
    false_positive_rate = false_positive_count / denominator
    mean_token_cost = token_total / denominator
    oracle_total = cumulative_reward if oracle_cumulative_reward is None else float(oracle_cumulative_reward)
    regret_proxy_vs_oracle = oracle_total - cumulative_reward
    risk_adjusted_utility = average_reward - 2.0 * false_positive_rate - 0.1 * mean_token_cost

    return {
        "average_reward": average_reward,
        "cumulative_reward": cumulative_reward,
        "verified_reuse_rate": verified_reuse_count / denominator,
        "accepted_rate": accepted_count / denominator,
        "false_positive_rate": false_positive_rate,
        "abstention_rate": abstention_count / denominator,
        "correct_abstention_rate": correct_abstention_count / denominator,
        "wrong_abstention_rate": wrong_abstention_count / denominator,
        "mean_latency_ms": latency_total / denominator,
        "mean_token_cost": mean_token_cost,
        "regret_proxy_vs_oracle": regret_proxy_vs_oracle,
        "risk_adjusted_utility": risk_adjusted_utility,
    }


def attach_regret_proxy(
    policy_metrics: Mapping[str, float],
    *,
    oracle_cumulative_reward: float,
) -> dict[str, float]:
    """Return metrics with regret recomputed against an oracle reward proxy."""
    updated = {metric_name: _safe_float(policy_metrics.get(metric_name)) for metric_name in METRIC_NAMES}
    policy_cumulative_reward = updated["cumulative_reward"]
    updated["regret_proxy_vs_oracle"] = float(oracle_cumulative_reward) - policy_cumulative_reward
    return updated


def evaluate_off_policy(
    episodes: Sequence[Mapping[str, Any]],
    *,
    oracle_cumulative_reward: float | None = None,
) -> dict[str, float]:
    """Compatibility name for the prompt's off-policy metric function."""
    return evaluate_policy_results(episodes, oracle_cumulative_reward=oracle_cumulative_reward)


def compute_off_policy_metrics(
    episodes: Sequence[Mapping[str, Any]],
    *,
    oracle_cumulative_reward: float | None = None,
) -> dict[str, float]:
    """Alias for callers that prefer an explicit metric-computation verb."""
    return evaluate_policy_results(episodes, oracle_cumulative_reward=oracle_cumulative_reward)


__all__ = [
    "METRIC_NAMES",
    "OFFLINE_LIMITATION_NOTE",
    "attach_regret_proxy",
    "compute_off_policy_metrics",
    "evaluate_off_policy",
    "evaluate_policy_results",
]
