"""Reward decomposition for RSCB-MC memory-control feedback."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .types import RewardComponents, RewardConfig

FEEDBACK_TYPES: tuple[str, ...] = (
    "fix_verified",
    "candidate_accepted",
    "candidate_rejected",
    "false_positive",
    "implicit_ignore",
    "correct_abstain",
    "wrong_abstain",
)


def _safe_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _validate_config(config: RewardConfig) -> RewardConfig:
    if not (config.gamma > config.alpha > config.beta):
        raise ValueError("RewardConfig must satisfy gamma > alpha > beta")
    if not (config.gamma > config.beta):
        raise ValueError("False-positive penalty must exceed accepted reward")
    return config


def default_reward_config() -> RewardConfig:
    """Return the default prompt-specified reward configuration."""
    return _validate_config(RewardConfig())


def false_positive_sensitive_reward_config() -> RewardConfig:
    """Return a conservative configuration with stronger false-positive aversion."""
    return _validate_config(RewardConfig(gamma=6.0, delta=1.25))


def load_reward_config(path: str | Path) -> RewardConfig:
    """Load reward weights from a JSON file without adding dependencies."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Reward config JSON must contain an object")
    defaults = default_reward_config()
    return _validate_config(
        RewardConfig(
            alpha=_safe_float(payload.get("alpha"), defaults.alpha),
            beta=_safe_float(payload.get("beta"), defaults.beta),
            kappa=_safe_float(payload.get("kappa"), defaults.kappa),
            gamma=_safe_float(payload.get("gamma"), defaults.gamma),
            delta=_safe_float(payload.get("delta"), defaults.delta),
            eta=_safe_float(payload.get("eta"), defaults.eta),
            lambda_token=_safe_float(
                payload.get("lambda_token", payload.get("lambda")),
                defaults.lambda_token,
            ),
        )
    )


def compute_reward(
    feedback_type: str,
    *,
    latency_cost: float = 0.0,
    token_cost: float = 0.0,
    config: RewardConfig | None = None,
    verified_fix: bool | None = None,
    accepted: bool | None = None,
    correct_abstain: bool | None = None,
    false_positive: bool | None = None,
    rejected: bool | None = None,
) -> RewardComponents:
    """Compute the prompt-defined reward and signed decomposition.

    Formula:
        r_t = alpha*1[verified_fix] + beta*1[accepted]
            + kappa*1[correct_abstain] - gamma*1[false_positive]
            - delta*1[rejected] - eta*latency_cost - lambda*token_cost
    """
    if feedback_type not in FEEDBACK_TYPES:
        allowed = ", ".join(FEEDBACK_TYPES)
        raise ValueError(f"Invalid feedback_type {feedback_type!r}; expected one of: {allowed}")

    reward_config = _validate_config(config or default_reward_config())

    verified_fix_flag = feedback_type == "fix_verified" if verified_fix is None else verified_fix
    accepted_flag = (
        feedback_type in {"fix_verified", "candidate_accepted"}
        if accepted is None
        else accepted
    )
    correct_abstain_flag = (
        feedback_type == "correct_abstain" if correct_abstain is None else correct_abstain
    )
    false_positive_flag = (
        feedback_type == "false_positive" if false_positive is None else false_positive
    )
    rejected_flag = (
        feedback_type in {"candidate_rejected", "wrong_abstain"}
        if rejected is None
        else rejected
    )

    verified_fix_reward = reward_config.alpha if verified_fix_flag else 0.0
    accepted_reward = reward_config.beta if accepted_flag else 0.0
    correct_abstain_reward = reward_config.kappa if correct_abstain_flag else 0.0
    false_positive_penalty = -reward_config.gamma if false_positive_flag else 0.0
    rejected_penalty = -reward_config.delta if rejected_flag else 0.0
    latency_penalty = -reward_config.eta * max(float(latency_cost), 0.0)
    token_penalty = -reward_config.lambda_token * max(float(token_cost), 0.0)
    total_reward = (
        verified_fix_reward
        + accepted_reward
        + correct_abstain_reward
        + false_positive_penalty
        + rejected_penalty
        + latency_penalty
        + token_penalty
    )
    return RewardComponents(
        verified_fix_reward=verified_fix_reward,
        accepted_reward=accepted_reward,
        correct_abstain_reward=correct_abstain_reward,
        false_positive_penalty=false_positive_penalty,
        rejected_penalty=rejected_penalty,
        latency_penalty=latency_penalty,
        token_penalty=token_penalty,
        total_reward=total_reward,
    )


__all__ = [
    "FEEDBACK_TYPES",
    "compute_reward",
    "load_reward_config",
    "default_reward_config",
    "false_positive_sensitive_reward_config",
]
