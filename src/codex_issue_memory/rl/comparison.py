"""Policy construction and deterministic offline comparison helpers.

The comparison harness intentionally keeps the package root as
``codex_issue_memory`` and performs no network or LLM calls.  Results are based
on logged-feedback replay, which is reproducible but not a counterfactual proof
that a policy would receive the same reward under live deployment.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .baselines import EpsilonGreedyPolicy, StaticAbstentionPolicy, StaticPolicy, UCB1Policy
from .linucb_policy import LinUCBPolicy
from .off_policy_eval import OFFLINE_LIMITATION_NOTE, attach_regret_proxy
from .oracle import OracleUpperBoundPolicy
from .policies import MemoryPolicy
from .replay import ReplayRecord, replay_policy
from .risk_sensitive import RiskSensitiveThompsonPolicy
from .thompson_policy import ThompsonPolicy
from .types import RewardConfig

SUPPORTED_POLICY_NAMES: tuple[str, ...] = (
    "static_policy",
    "static_abstention",
    "epsilon_greedy",
    "ucb1",
    "thompson",
    "linucb",
    "risk_sensitive_thompson",
    "full_rscb_mc",
    "oracle_upper_bound",
)


def _policy_parameters(config: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if config is None:
        return {}
    nested = config.get("policy_parameters")
    if isinstance(nested, Mapping):
        merged: dict[str, Any] = dict(config)
        merged.update(dict(nested))
        return merged
    return config


def _safe_float(value: object, default: float) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float, str)):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _safe_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    return default


def _risk_sensitive_policy(params: Mapping[str, Any], seed: int, *, default_mu: float) -> RiskSensitiveThompsonPolicy:
    return RiskSensitiveThompsonPolicy(
        rho=_safe_float(params.get("rho"), 0.5),
        mu=_safe_float(params.get("mu"), default_mu),
        lambda_cost=_safe_float(params.get("lambda_cost", params.get("lambda")), 0.1),
        context_weight=_safe_float(params.get("context_weight"), 0.45),
        safety_risk_weight=_safe_float(params.get("safety_risk_weight"), 1.25),
        abstention_bias=_safe_float(params.get("abstention_bias"), 0.75),
        safety_margin_threshold=_safe_float(params.get("safety_margin_threshold"), 0.03),
        safety_fp_threshold=_safe_float(params.get("safety_fp_threshold"), 0.10),
        entropy_safety_threshold=_safe_float(params.get("entropy_safety_threshold"), 0.75),
        entropy_fp_threshold=_safe_float(params.get("entropy_fp_threshold"), 0.14),
        entropy_margin_threshold=_safe_float(params.get("entropy_margin_threshold"), 0.12),
        learned_fp_risk_weight=_safe_float(params.get("learned_fp_risk_weight"), 0.50),
        learned_fp_similarity_threshold=_safe_float(params.get("learned_fp_similarity_threshold"), 0.35),
        contextual_model_weight=_safe_float(params.get("contextual_model_weight"), 0.20),
        contextual_risk_model_weight=_safe_float(params.get("contextual_risk_model_weight"), 0.25),
        contextual_learning_rate=_safe_float(params.get("contextual_learning_rate"), 0.05),
        contextual_l2=_safe_float(params.get("contextual_l2"), 0.001),
        contextual_reward_scale=_safe_float(params.get("contextual_reward_scale"), 10.0),
        theoretical_exploration_weight=_safe_float(params.get("theoretical_exploration_weight"), 0.03),
        risk_confidence_penalty_weight=_safe_float(params.get("risk_confidence_penalty_weight"), 0.04),
        rl_safety_bypass_enabled=_safe_bool(params.get("rl_safety_bypass_enabled"), True),
        rl_trust_min_updates=max(1, int(_safe_float(params.get("rl_trust_min_updates"), 2.0))),
        rl_trust_value_threshold=_safe_float(params.get("rl_trust_value_threshold"), 0.08),
        rl_trust_risk_threshold=_safe_float(params.get("rl_trust_risk_threshold"), 0.45),
        rl_trust_confidence_threshold=_safe_float(params.get("rl_trust_confidence_threshold"), 0.45),
        rl_trust_margin=_safe_float(params.get("rl_trust_margin"), 0.02),
        seed=seed,
    )


def _named(policy: MemoryPolicy, policy_name: str) -> MemoryPolicy:
    setattr(policy, "policy_name", policy_name)
    return policy


def build_policy_by_name(name: str, config: Mapping[str, Any] | None, seed: int) -> MemoryPolicy:
    """Build a supported policy by stable comparison name."""
    normalized = str(name)
    params = _policy_parameters(config)
    if normalized == "static_policy":
        priority = params.get("priority_order")
        if isinstance(priority, list):
            return _named(StaticPolicy(priority_order=[str(action) for action in priority]), normalized)
        return _named(StaticPolicy(), normalized)
    if normalized == "static_abstention":
        return _named(
            StaticAbstentionPolicy(
                margin_threshold=_safe_float(params.get("margin_threshold", params.get("min_score_margin")), 0.1),
                top1_threshold=_safe_float(params.get("top1_threshold", params.get("match_score")), 0.75),
            ),
            normalized,
        )
    if normalized == "epsilon_greedy":
        return _named(
            EpsilonGreedyPolicy(epsilon=_safe_float(params.get("epsilon", params.get("exploration")), 0.1), seed=seed),
            normalized,
        )
    if normalized == "ucb1":
        return _named(UCB1Policy(c=_safe_float(params.get("c", params.get("confidence_scale")), 1.0)), normalized)
    if normalized == "thompson":
        return _named(
            ThompsonPolicy(
                seed=seed,
                alpha=_safe_float(params.get("alpha", params.get("prior_alpha")), 1.0),
                beta=_safe_float(params.get("beta", params.get("prior_beta")), 1.0),
            ),
            normalized,
        )
    if normalized == "linucb":
        return _named(
            LinUCBPolicy(
                c=_safe_float(params.get("c", params.get("alpha")), 1.0),
                risk_penalty=_safe_float(params.get("risk_penalty"), 0.0),
            ),
            normalized,
        )
    if normalized == "risk_sensitive_thompson":
        return _named(
            _risk_sensitive_policy(params, seed, default_mu=2.0),
            normalized,
        )
    if normalized == "full_rscb_mc":
        return _named(
            _risk_sensitive_policy(params, seed, default_mu=2.5),
            normalized,
        )
    if normalized == "oracle_upper_bound":
        return _named(OracleUpperBoundPolicy(experiment_mode=True), normalized)
    supported = ", ".join(SUPPORTED_POLICY_NAMES)
    raise ValueError(f"Unsupported policy {name!r}; expected one of: {supported}")


def list_supported_policies() -> list[str]:
    """Return supported policy comparison names in deterministic order."""
    return list(SUPPORTED_POLICY_NAMES)


def _aggregate_metrics(runs: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    if not runs:
        return {}
    metric_names: set[str] = set()
    for run in runs:
        metrics = run.get("metrics", {})
        if isinstance(metrics, Mapping):
            metric_names.update(str(metric_name) for metric_name in metrics.keys())
    aggregates: dict[str, float] = {}
    for metric_name in sorted(metric_names):
        total = 0.0
        count = 0
        for run in runs:
            metrics = run.get("metrics", {})
            if isinstance(metrics, Mapping):
                total += _safe_float(metrics.get(metric_name), 0.0)
                count += 1
        aggregates[metric_name] = total / float(count) if count else 0.0
    return aggregates


def compare_policies(
    policy_names: Sequence[str],
    events: Sequence[ReplayRecord],
    reward_config: RewardConfig,
    seeds: Sequence[int],
) -> dict[str, Any]:
    """Replay named policies across seeds and attach oracle regret proxies."""
    requested_names = [str(name) for name in policy_names]
    replay_seeds = [int(seed) for seed in seeds] or [0]
    results: dict[str, list[dict[str, Any]]] = {name: [] for name in requested_names}

    for seed in replay_seeds:
        oracle_result: dict[str, Any] | None = None
        if "oracle_upper_bound" in requested_names:
            oracle_policy = build_policy_by_name("oracle_upper_bound", {}, seed)
            oracle_result = replay_policy(oracle_policy, events, reward_config, seed)
            results["oracle_upper_bound"].append(oracle_result)

        oracle_cumulative = None
        if oracle_result is not None:
            metrics = oracle_result.get("metrics", {})
            if isinstance(metrics, Mapping):
                oracle_cumulative = _safe_float(metrics.get("cumulative_reward"), 0.0)

        for name in requested_names:
            if name == "oracle_upper_bound":
                continue
            policy = build_policy_by_name(name, {}, seed)
            result = replay_policy(policy, events, reward_config, seed)
            if oracle_cumulative is not None and isinstance(result.get("metrics"), Mapping):
                result["metrics"] = attach_regret_proxy(
                    result["metrics"],
                    oracle_cumulative_reward=oracle_cumulative,
                )
            results[name].append(result)

        if oracle_result is not None and oracle_cumulative is not None:
            oracle_result["metrics"] = attach_regret_proxy(
                oracle_result["metrics"],
                oracle_cumulative_reward=oracle_cumulative,
            )

    aggregate_metrics = {name: _aggregate_metrics(results.get(name, [])) for name in requested_names}
    oracle_dominates = True
    if "oracle_upper_bound" in aggregate_metrics:
        oracle_reward = aggregate_metrics["oracle_upper_bound"].get("cumulative_reward", 0.0)
        oracle_dominates = all(
            oracle_reward >= metrics.get("cumulative_reward", 0.0)
            for name, metrics in aggregate_metrics.items()
            if name != "oracle_upper_bound"
        )

    return {
        "policy_names": requested_names,
        "seeds": replay_seeds,
        "results": results,
        "by_policy": results,
        "aggregate_metrics": aggregate_metrics,
        "oracle_upper_bound_dominates": oracle_dominates,
        "offline_limitation": OFFLINE_LIMITATION_NOTE,
        "oracle_upper_bound_note": (
            "Oracle uses logged gold metadata when present; if rewards are replayed from logged feedback only, "
            "it is an upper-bound proxy rather than a guaranteed counterfactual optimum."
        ),
    }


__all__ = [
    "SUPPORTED_POLICY_NAMES",
    "build_policy_by_name",
    "compare_policies",
    "list_supported_policies",
]
