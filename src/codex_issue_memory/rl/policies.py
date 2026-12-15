"""Deterministic policy algorithms for RSCB-MC memory-control experiments.

The classes in this module share the Stage 03 policy interface:
``select_action(context, available_actions)``, ``update(decision, reward)``,
``to_dict()``, ``from_dict(data)``, and ``reset(seed)``.  They intentionally
avoid network access and third-party numerical dependencies so benchmark replay
is reproducible inside the package's existing stdlib-only RL core.
"""

from __future__ import annotations

import math
import random
from copy import deepcopy
from typing import Any, Protocol

from .actions import available_default_actions, get_action_metadata, validate_action
from .types import PolicyDecision, RLContext, RewardComponents

DEFAULT_STATIC_PRIORITY: tuple[str, ...] = (
    "top1_resolution",
    "top3_summary",
    "high_precision_retrieval",
    "abstain",
    "ask_feedback",
    "no_memory",
    "high_recall_retrieval",
)


class MemoryPolicy(Protocol):
    """Common policy protocol for offline RSCB-MC comparison algorithms."""

    policy_name: str

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        """Choose one valid action for the supplied context."""
        ...

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        """Update policy state from one decision and reward observation."""
        ...

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible policy checkpoint dictionary."""
        ...

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Any:
        """Restore a policy from ``to_dict`` output."""
        ...

    def reset(self, seed: int | None = None) -> None:
        """Reset learned state and optionally replace the RNG seed."""
        ...


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "on"}:
            return True
        if normalized in {"0", "false", "no", "n", "off"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _validated_available_actions(available_actions: list[str]) -> list[str]:
    if not available_actions:
        raise ValueError("available_actions must contain at least one action")
    validated: list[str] = []
    for action_key in available_actions:
        validate_action(action_key)
        if action_key not in validated:
            validated.append(action_key)
    return validated


def _known_actions() -> list[str]:
    return available_default_actions()


def _as_float_dict(value: Any) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    return {str(key): _safe_float(item) for key, item in value.items()}


def _as_int_dict(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    return {str(key): _safe_int(item) for key, item in value.items()}


def _choose_max(scores: dict[str, float], tie_order: list[str]) -> str:
    best_action = tie_order[0]
    best_score = scores[best_action]
    for action_key in tie_order[1:]:
        score = scores[action_key]
        if score > best_score:
            best_action = action_key
            best_score = score
    return best_action


def _make_decision(
    *,
    policy_name: str,
    selected_action: str,
    context: RLContext,
    action_scores: dict[str, float],
    risk_estimate: float = 0.0,
    reason: str = "",
    extra_metadata: dict[str, Any] | None = None,
) -> PolicyDecision:
    selected_score = float(action_scores.get(selected_action, 0.0))
    metadata: dict[str, Any] = {
        "policy_name": policy_name,
        "selected_action": selected_action,
        "action_scores": {key: float(value) for key, value in action_scores.items()},
        "context_vector": context.to_vector(),
        "risk_estimate": float(risk_estimate),
        "selected_score": selected_score,
    }
    if extra_metadata:
        metadata.update(extra_metadata)
    return PolicyDecision(
        action_key=selected_action,
        context=context,
        score=selected_score,
        reason=reason,
        metadata=metadata,
    )


def _is_positive_reward(reward: RewardComponents) -> bool:
    return float(reward.total_reward) > 0.0


def _reward_outcome(reward: RewardComponents, action_key: str = "") -> str:
    """Infer the feedback label represented by a reward decomposition.

    ``RewardComponents`` does not carry the original feedback label, so
    abstention-specific negative rewards are disambiguated from candidate
    rejection using the selected action.
    """
    if reward.false_positive_penalty < 0.0:
        return "false_positive"
    if reward.verified_fix_reward > 0.0:
        return "fix_verified"
    if reward.correct_abstain_reward > 0.0:
        return "correct_abstain"
    if reward.accepted_reward > 0.0:
        return "candidate_accepted"
    if reward.rejected_penalty < 0.0:
        if action_key == "abstain":
            return "wrong_abstain"
        return "candidate_rejected"
    return "implicit_ignore"


def _normalized_cost(action_key: str) -> float:
    metadata = get_action_metadata(action_key)
    token_cost = _safe_float(metadata.get("expected_token_cost")) / 520.0
    latency_cost = _safe_float(metadata.get("expected_latency_cost")) / 70.0
    return max(0.0, min(1.0, (token_cost + latency_cost) / 2.0))


class StaticPolicy:
    """Deterministic fixed-priority baseline."""

    policy_name = "static"

    def __init__(self, priority_order: list[str] | None = None) -> None:
        self.priority_order = list(priority_order or DEFAULT_STATIC_PRIORITY)
        for action_key in self.priority_order:
            validate_action(action_key)

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        available = _validated_available_actions(available_actions)
        action_scores: dict[str, float] = {}
        for action_key in available:
            if action_key in self.priority_order:
                action_scores[action_key] = float(len(self.priority_order) - self.priority_order.index(action_key))
            else:
                action_scores[action_key] = 0.0
        selected = _choose_max(action_scores, available)
        return _make_decision(
            policy_name=self.policy_name,
            selected_action=selected,
            context=context,
            action_scores=action_scores,
            risk_estimate=0.0,
            reason="fixed-priority",
            extra_metadata={"priority_order": list(self.priority_order)},
        )

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"policy_name": self.policy_name, "priority_order": list(self.priority_order)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Any:
        priority = data.get("priority_order")
        if isinstance(priority, list):
            return cls(priority_order=[str(item) for item in priority])
        return cls()

    def reset(self, seed: int | None = None) -> None:
        return None


class StaticAbstentionPolicy:
    """Deterministic abstention baseline for low-margin or low-confidence contexts."""

    policy_name = "static_abstention"

    def __init__(self, margin_threshold: float = 0.1, top1_threshold: float = 0.75) -> None:
        self.margin_threshold = float(margin_threshold)
        self.top1_threshold = float(top1_threshold)

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        available = _validated_available_actions(available_actions)
        abstain_action = "abstain" if "abstain" in available else available[0]
        top1_action = "top1_resolution" if "top1_resolution" in available else abstain_action
        selected = top1_action if context.top1_score >= self.top1_threshold and context.score_margin >= self.margin_threshold else abstain_action
        action_scores = {action_key: 0.0 for action_key in available}
        for action_key in available:
            if action_key == "top1_resolution":
                action_scores[action_key] = float(context.top1_score + context.score_margin)
            elif action_key == "abstain":
                action_scores[action_key] = float(1.0 - max(context.score_margin, 0.0))
        return _make_decision(
            policy_name=self.policy_name,
            selected_action=selected,
            context=context,
            action_scores=action_scores,
            risk_estimate=max(0.0, min(1.0, 1.0 - context.score_margin)),
            reason="threshold-abstention",
            extra_metadata={
                "margin_threshold": self.margin_threshold,
                "top1_threshold": self.top1_threshold,
            },
        )

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_name": self.policy_name,
            "margin_threshold": self.margin_threshold,
            "top1_threshold": self.top1_threshold,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Any:
        return cls(
            margin_threshold=_safe_float(data.get("margin_threshold"), 0.1),
            top1_threshold=_safe_float(data.get("top1_threshold"), 0.75),
        )

    def reset(self, seed: int | None = None) -> None:
        return None


class EpsilonGreedyPolicy:
    """Non-contextual epsilon-greedy action-value baseline."""

    policy_name = "epsilon_greedy"

    def __init__(self, epsilon: float = 0.1, seed: int | None = 0) -> None:
        self.epsilon = float(epsilon)
        self.seed = seed
        self._rng = random.Random(seed)
        self.counts: dict[str, int] = {action: 0 for action in _known_actions()}
        self.values: dict[str, float] = {action: 0.0 for action in _known_actions()}

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        available = _validated_available_actions(available_actions)
        action_scores = {action_key: self.values.get(action_key, 0.0) for action_key in available}
        explore = self._rng.random() < self.epsilon
        selected = available[self._rng.randrange(len(available))] if explore else _choose_max(action_scores, available)
        return _make_decision(
            policy_name=self.policy_name,
            selected_action=selected,
            context=context,
            action_scores=action_scores,
            reason="epsilon-random" if explore else "greedy-mean-reward",
            extra_metadata={"epsilon": self.epsilon, "counts": dict(self.counts)},
        )

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        action_key = decision.action_key
        validate_action(action_key)
        count = self.counts.get(action_key, 0) + 1
        old_value = self.values.get(action_key, 0.0)
        self.counts[action_key] = count
        self.values[action_key] = old_value + (float(reward.total_reward) - old_value) / float(count)

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_name": self.policy_name,
            "epsilon": self.epsilon,
            "seed": self.seed,
            "counts": dict(self.counts),
            "values": dict(self.values),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Any:
        policy = cls(epsilon=_safe_float(data.get("epsilon"), 0.1), seed=data.get("seed") if isinstance(data.get("seed"), int) else None)
        policy.counts.update(_as_int_dict(data.get("counts")))
        policy.values.update(_as_float_dict(data.get("values")))
        return policy

    def reset(self, seed: int | None = None) -> None:
        if seed is not None:
            self.seed = seed
        self._rng = random.Random(self.seed)
        self.counts = {action: 0 for action in _known_actions()}
        self.values = {action: 0.0 for action in _known_actions()}


class UCB1Policy:
    """Non-contextual UCB1 baseline with optimistic untried-action ordering."""

    policy_name = "ucb1"

    def __init__(self, c: float = 1.0) -> None:
        self.c = float(c)
        self.counts: dict[str, int] = {action: 0 for action in _known_actions()}
        self.values: dict[str, float] = {action: 0.0 for action in _known_actions()}
        self.total_count = 0

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        available = _validated_available_actions(available_actions)
        for action_key in available:
            if self.counts.get(action_key, 0) == 0:
                action_scores = {candidate: self._score(candidate) for candidate in available}
                action_scores[action_key] = 1.0e12
                return _make_decision(
                    policy_name=self.policy_name,
                    selected_action=action_key,
                    context=context,
                    action_scores=action_scores,
                    reason="ucb-untried-action",
                    extra_metadata={"c": self.c, "counts": dict(self.counts)},
                )
        action_scores = {action_key: self._score(action_key) for action_key in available}
        selected = _choose_max(action_scores, available)
        return _make_decision(
            policy_name=self.policy_name,
            selected_action=selected,
            context=context,
            action_scores=action_scores,
            reason="ucb1-confidence-bound",
            extra_metadata={"c": self.c, "counts": dict(self.counts)},
        )

    def _score(self, action_key: str) -> float:
        count = self.counts.get(action_key, 0)
        if count <= 0:
            return 1.0e12
        t = max(self.total_count, 1)
        return self.values.get(action_key, 0.0) + self.c * math.sqrt(math.log(float(t)) / float(count))

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        action_key = decision.action_key
        validate_action(action_key)
        self.total_count += 1
        count = self.counts.get(action_key, 0) + 1
        old_value = self.values.get(action_key, 0.0)
        self.counts[action_key] = count
        self.values[action_key] = old_value + (float(reward.total_reward) - old_value) / float(count)

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_name": self.policy_name,
            "c": self.c,
            "counts": dict(self.counts),
            "values": dict(self.values),
            "total_count": self.total_count,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Any:
        policy = cls(c=_safe_float(data.get("c"), 1.0))
        policy.counts.update(_as_int_dict(data.get("counts")))
        policy.values.update(_as_float_dict(data.get("values")))
        policy.total_count = _safe_int(data.get("total_count"), sum(policy.counts.values()))
        return policy

    def reset(self, seed: int | None = None) -> None:
        self.counts = {action: 0 for action in _known_actions()}
        self.values = {action: 0.0 for action in _known_actions()}
        self.total_count = 0


class ThompsonPolicy:
    """Risk-neutral action-level Beta Thompson-sampling baseline."""

    policy_name = "thompson"

    def __init__(self, seed: int | None = 0, alpha: float = 1.0, beta: float = 1.0) -> None:
        self.seed = seed
        self.prior_alpha = float(alpha)
        self.prior_beta = float(beta)
        self._rng = random.Random(seed)
        self.alpha: dict[str, float] = {action: self.prior_alpha for action in _known_actions()}
        self.beta: dict[str, float] = {action: self.prior_beta for action in _known_actions()}

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        available = _validated_available_actions(available_actions)
        action_scores = {
            action_key: self._rng.betavariate(
                max(self.alpha.get(action_key, self.prior_alpha), 1e-9),
                max(self.beta.get(action_key, self.prior_beta), 1e-9),
            )
            for action_key in available
        }
        selected = _choose_max(action_scores, available)
        return _make_decision(
            policy_name=self.policy_name,
            selected_action=selected,
            context=context,
            action_scores=action_scores,
            risk_estimate=1.0 - self.posterior_mean(selected),
            reason="beta-thompson-sample",
            extra_metadata={"alpha": dict(self.alpha), "beta": dict(self.beta)},
        )

    def posterior_mean(self, action_key: str) -> float:
        a = self.alpha.get(action_key, self.prior_alpha)
        b = self.beta.get(action_key, self.prior_beta)
        return a / (a + b)

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        action_key = decision.action_key
        validate_action(action_key)
        if _is_positive_reward(reward):
            self.alpha[action_key] = self.alpha.get(action_key, self.prior_alpha) + 1.0
        else:
            self.beta[action_key] = self.beta.get(action_key, self.prior_beta) + 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_name": self.policy_name,
            "seed": self.seed,
            "prior_alpha": self.prior_alpha,
            "prior_beta": self.prior_beta,
            "alpha": dict(self.alpha),
            "beta": dict(self.beta),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Any:
        seed = data.get("seed") if isinstance(data.get("seed"), int) else None
        policy = cls(seed=seed, alpha=_safe_float(data.get("prior_alpha"), 1.0), beta=_safe_float(data.get("prior_beta"), 1.0))
        policy.alpha.update(_as_float_dict(data.get("alpha")))
        policy.beta.update(_as_float_dict(data.get("beta")))
        return policy

    def reset(self, seed: int | None = None) -> None:
        if seed is not None:
            self.seed = seed
        self._rng = random.Random(self.seed)
        self.alpha = {action: self.prior_alpha for action in _known_actions()}
        self.beta = {action: self.prior_beta for action in _known_actions()}


class RiskSensitiveThompsonPolicy:
    """Risk-sensitive RSCB-MC policy with per-action Beta posteriors.

    Despite the historical Thompson name, the Stage 03 benchmark score uses the
    posterior expectations specified in the prompt rather than stochastic samples:
    quality + rho*adoption - mu*false_positive - lambda_cost*normalized_cost.
    """

    policy_name = "risk_sensitive_thompson"

    def __init__(
        self,
        *,
        rho: float = 0.5,
        mu: float = 2.0,
        lambda_cost: float = 0.1,
        context_weight: float = 0.45,
        safety_risk_weight: float = 1.25,
        abstention_bias: float = 0.75,
        safety_margin_threshold: float = 0.03,
        safety_fp_threshold: float = 0.10,
        entropy_safety_threshold: float = 0.75,
        entropy_fp_threshold: float = 0.14,
        entropy_margin_threshold: float = 0.12,
        learned_fp_risk_weight: float = 0.50,
        learned_fp_similarity_threshold: float = 0.35,
        contextual_model_weight: float = 0.20,
        contextual_risk_model_weight: float = 0.25,
        contextual_learning_rate: float = 0.05,
        contextual_l2: float = 0.001,
        contextual_reward_scale: float = 10.0,
        theoretical_exploration_weight: float = 0.03,
        risk_confidence_penalty_weight: float = 0.04,
        rl_safety_bypass_enabled: bool = True,
        rl_trust_min_updates: int = 2,
        rl_trust_value_threshold: float = 0.08,
        rl_trust_risk_threshold: float = 0.45,
        rl_trust_confidence_threshold: float = 0.45,
        rl_trust_margin: float = 0.02,
        seed: int | None = 0,
    ) -> None:
        self.rho = float(rho)
        self.mu = float(mu)
        self.lambda_cost = float(lambda_cost)
        self.context_weight = float(context_weight)
        self.safety_risk_weight = float(safety_risk_weight)
        self.abstention_bias = float(abstention_bias)
        self.safety_margin_threshold = float(safety_margin_threshold)
        self.safety_fp_threshold = float(safety_fp_threshold)
        self.entropy_safety_threshold = float(entropy_safety_threshold)
        self.entropy_fp_threshold = float(entropy_fp_threshold)
        self.entropy_margin_threshold = float(entropy_margin_threshold)
        self.learned_fp_risk_weight = float(learned_fp_risk_weight)
        self.learned_fp_similarity_threshold = float(learned_fp_similarity_threshold)
        self.contextual_model_weight = float(contextual_model_weight)
        self.contextual_risk_model_weight = float(contextual_risk_model_weight)
        self.contextual_learning_rate = float(contextual_learning_rate)
        self.contextual_l2 = float(contextual_l2)
        self.contextual_reward_scale = max(float(contextual_reward_scale), 1e-6)
        self.theoretical_exploration_weight = float(theoretical_exploration_weight)
        self.risk_confidence_penalty_weight = float(risk_confidence_penalty_weight)
        self.rl_safety_bypass_enabled = bool(rl_safety_bypass_enabled)
        self.rl_trust_min_updates = max(1, int(rl_trust_min_updates))
        self.rl_trust_value_threshold = float(rl_trust_value_threshold)
        self.rl_trust_risk_threshold = float(rl_trust_risk_threshold)
        self.rl_trust_confidence_threshold = float(rl_trust_confidence_threshold)
        self.rl_trust_margin = float(rl_trust_margin)
        self.seed = seed
        self._rng = random.Random(seed)
        self.quality_success: dict[str, float] = {action: 1.0 for action in _known_actions()}
        self.quality_failure: dict[str, float] = {action: 1.0 for action in _known_actions()}
        self.adoption_success: dict[str, float] = {action: 1.0 for action in _known_actions()}
        self.adoption_failure: dict[str, float] = {action: 1.0 for action in _known_actions()}
        self.fp_success: dict[str, float] = {action: 1.0 for action in _known_actions()}
        self.fp_failure: dict[str, float] = {action: 1.0 for action in _known_actions()}
        self.context_fp_count = 0.0
        self.context_safe_count = 0.0
        self.context_fp_centroid = [0.0 for _ in range(16)]
        self.context_safe_centroid = [0.0 for _ in range(16)]
        self.context_reward_weights: dict[str, list[float]] = {action: [0.0 for _ in range(17)] for action in _known_actions()}
        self.context_risk_weights: dict[str, list[float]] = {action: [0.0 for _ in range(17)] for action in _known_actions()}
        self.context_update_counts: dict[str, int] = {action: 0 for action in _known_actions()}

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        available = _validated_available_actions(available_actions)
        action_scores = {action_key: self._score_action(action_key, context) for action_key in available}
        safety_risk = self.combined_safety_risk(context)
        selected = _choose_max(action_scores, available)
        reason = "risk-sensitive-contextual-score"
        trusted_injection = self._trusted_rl_injection(available, action_scores, context, safety_risk)
        if self._should_safety_abstain(context):
            if trusted_injection is not None:
                selected = trusted_injection
                reason = "rl-trusted-contextual-injection"
            else:
                for safe_action in ("abstain", "no_memory", "ask_feedback"):
                    if safe_action in available:
                        selected = safe_action
                        action_scores[safe_action] = max(action_scores.values()) + 1.0 + safety_risk
                        reason = "contextual-safety-abstention"
                        break
        return _make_decision(
            policy_name=self.policy_name,
            selected_action=selected,
            context=context,
            action_scores=action_scores,
            risk_estimate=max(self.false_positive_mean(selected), safety_risk),
            reason=reason,
            extra_metadata={
                "rho": self.rho,
                "mu": self.mu,
                "lambda_cost": self.lambda_cost,
                "context_weight": self.context_weight,
                "safety_risk_weight": self.safety_risk_weight,
                "abstention_bias": self.abstention_bias,
                "safety_margin_threshold": self.safety_margin_threshold,
                "safety_fp_threshold": self.safety_fp_threshold,
                "entropy_safety_threshold": self.entropy_safety_threshold,
                "entropy_fp_threshold": self.entropy_fp_threshold,
                "entropy_margin_threshold": self.entropy_margin_threshold,
                "learned_fp_risk_weight": self.learned_fp_risk_weight,
                "learned_fp_similarity_threshold": self.learned_fp_similarity_threshold,
                "contextual_model_weight": self.contextual_model_weight,
                "contextual_risk_model_weight": self.contextual_risk_model_weight,
                "contextual_learning_rate": self.contextual_learning_rate,
                "contextual_l2": self.contextual_l2,
                "contextual_reward_scale": self.contextual_reward_scale,
                "theoretical_exploration_weight": self.theoretical_exploration_weight,
                "risk_confidence_penalty_weight": self.risk_confidence_penalty_weight,
                "rl_safety_bypass_enabled": self.rl_safety_bypass_enabled,
                "rl_trust_min_updates": self.rl_trust_min_updates,
                "rl_trust_value_threshold": self.rl_trust_value_threshold,
                "rl_trust_risk_threshold": self.rl_trust_risk_threshold,
                "rl_trust_confidence_threshold": self.rl_trust_confidence_threshold,
                "rl_trust_margin": self.rl_trust_margin,
                "trusted_rl_injection": trusted_injection,
                "contextual_confidence": self.contextual_confidence(context),
                "contextual_safety_risk": self.contextual_safety_risk(context),
                "learned_false_positive_risk": self.learned_false_positive_risk(context),
                "contextual_action_value": self.contextual_action_value(selected, context),
                "contextual_action_risk": self.contextual_action_risk(selected, context),
                "ucb_confidence_bonus": self.ucb_confidence_bonus(selected),
                "risk_confidence_penalty": self.risk_confidence_penalty(selected),
                "combined_safety_risk": safety_risk,
                "quality_mean": self.quality_mean(selected),
                "adoption_mean": self.adoption_mean(selected),
                "false_positive_mean": self.false_positive_mean(selected),
            },
        )

    def _score_action(self, action_key: str, context: RLContext | None = None) -> float:
        score = (
            self.quality_mean(action_key)
            + self.rho * self.adoption_mean(action_key)
            - self.mu * self.false_positive_mean(action_key)
            - self.lambda_cost * _normalized_cost(action_key)
        )
        if context is None:
            return score

        confidence = self.contextual_confidence(context)
        safety_risk = self.combined_safety_risk(context)
        contextual_value = self.contextual_action_value(action_key, context)
        contextual_risk = self.contextual_action_risk(action_key, context)
        confidence_bonus = self.theoretical_exploration_weight * self.ucb_confidence_bonus(action_key)
        risk_penalty = self.risk_confidence_penalty_weight * self.risk_confidence_penalty(action_key) * safety_risk
        metadata = get_action_metadata(action_key)
        is_injection = bool(metadata.get("is_memory_injection"))
        is_abstention = bool(metadata.get("is_abstention")) or action_key == "no_memory"
        score += confidence_bonus
        score += self.contextual_model_weight * contextual_value
        if is_injection:
            score += self.context_weight * confidence
            score -= self.safety_risk_weight * safety_risk
            score -= self.contextual_risk_model_weight * contextual_risk
            score -= risk_penalty
            if action_key == "high_precision_retrieval":
                score += 0.10 * confidence
            elif action_key == "high_recall_retrieval":
                score -= 0.20 * safety_risk
        elif is_abstention:
            score += self.abstention_bias * safety_risk
            score += 0.25 * self.contextual_risk_model_weight * max(self.contextual_action_risk(action, context) for action in _known_actions())
            score -= 0.35 * self.context_weight * confidence
        else:
            score += 0.5 * self.abstention_bias * safety_risk
            score += 0.15 * self.contextual_risk_model_weight * max(self.contextual_action_risk(action, context) for action in _known_actions())
            score -= 0.15 * self.context_weight * confidence
        return score

    def _trusted_rl_injection(
        self,
        available: list[str],
        action_scores: dict[str, float],
        context: RLContext,
        safety_risk: float,
    ) -> str | None:
        """Return a learned-safe injection action allowed to bypass hard abstention.

        This is the explicit "trust the RL layer more" gate.  It does not
        disable safety globally: the bypass requires action-specific online
        contextual evidence, a low learned FP risk, enough retrieval confidence,
        and a normal score advantage over the best safe action.  Runtime cost is
        bounded by the fixed action set and 17-dimensional dot products.
        """
        if not self.rl_safety_bypass_enabled:
            return None
        if self.contextual_confidence(context) < self.rl_trust_confidence_threshold:
            return None
        if safety_risk >= 0.95:
            return None
        injection_actions: list[str] = []
        safe_actions: list[str] = []
        for action_key in available:
            metadata = get_action_metadata(action_key)
            if bool(metadata.get("is_memory_injection")):
                injection_actions.append(action_key)
            else:
                safe_actions.append(action_key)
        if not injection_actions:
            return None
        best_injection = _choose_max({action: action_scores[action] for action in injection_actions}, injection_actions)
        best_safe_score = max((action_scores.get(action, float("-inf")) for action in safe_actions), default=float("-inf"))
        if action_scores.get(best_injection, float("-inf")) < best_safe_score + self.rl_trust_margin:
            return None
        if self.context_update_counts.get(best_injection, 0) < self.rl_trust_min_updates:
            return None
        if self.contextual_action_value(best_injection, context) < self.rl_trust_value_threshold:
            return None
        if self.contextual_action_risk(best_injection, context) > self.rl_trust_risk_threshold:
            return None
        return best_injection

    def action_observation_count(self, action_key: str) -> float:
        """Return observed feedback count for an action, excluding Beta priors."""
        validate_action(action_key)
        return max(
            0.0,
            self.quality_success.get(action_key, 1.0)
            + self.quality_failure.get(action_key, 1.0)
            + self.adoption_success.get(action_key, 1.0)
            + self.adoption_failure.get(action_key, 1.0)
            + self.fp_success.get(action_key, 1.0)
            + self.fp_failure.get(action_key, 1.0)
            - 6.0,
        )

    def total_observation_count(self) -> float:
        """Return total observed policy feedback count, excluding initial priors."""
        return sum(self.action_observation_count(action_key) for action_key in _known_actions())

    def ucb_confidence_bonus(self, action_key: str) -> float:
        """UCB-style optimism term used by RSCB-MC for cheap online exploration.

        The term is O(1) over the fixed action set and gives the policy a more
        standard confidence-bound interpretation without adding training cost.
        """
        validate_action(action_key)
        total = max(self.total_observation_count(), 1.0)
        count = self.action_observation_count(action_key)
        return math.sqrt(math.log(total + 2.0) / (count + 1.0))

    def risk_confidence_penalty(self, action_key: str) -> float:
        """Risk-side confidence penalty for unsafe-memory exploration.

        Injection actions with little false-positive evidence receive a larger
        uncertainty penalty in risky contexts, yielding a simple upper-confidence
        risk bound rather than pure posterior-mean risk.
        """
        validate_action(action_key)
        total = max(self.total_observation_count(), 1.0)
        fp_observations = max(
            0.0,
            self.fp_success.get(action_key, 1.0) + self.fp_failure.get(action_key, 1.0) - 2.0,
        )
        return math.sqrt(math.log(total + 2.0) / (fp_observations + 1.0))

    @staticmethod
    def _clip01(value: float) -> float:
        return max(0.0, min(1.0, float(value)))

    def contextual_confidence(self, context: RLContext) -> float:
        """Estimate whether current retrieval evidence is safe to inject.

        This uses only replay/runtime context features, not gold labels.  It
        gives RSCB-MC a real contextual safety signal instead of relying only on
        action-level posterior means, which was too slow to react to
        hard-negative and false-positive clusters.
        """
        signature_match = (
            self._clip01(context.command_signature_match)
            + self._clip01(context.path_signature_match)
            + self._clip01(context.stack_signature_match)
        ) / 3.0
        margin_strength = self._clip01(context.score_margin / 0.20)
        return self._clip01(
            0.30 * self._clip01(context.top1_score)
            + 0.20 * margin_strength
            + 0.15 * self._clip01(context.family_confidence)
            + 0.15 * self._clip01(context.entity_match_ratio)
            + 0.10 * signature_match
            + 0.10 * self._clip01(context.historical_acceptance_rate)
            - 0.20 * self._clip01(context.historical_false_positive_rate)
        )

    def contextual_safety_risk(self, context: RLContext) -> float:
        """Estimate false-positive/unsafe-injection risk from context only."""
        low_margin = self._clip01((0.12 - float(context.score_margin)) / 0.12)
        low_top1 = self._clip01((0.78 - float(context.top1_score)) / 0.78)
        low_family = self._clip01((0.72 - float(context.family_confidence)) / 0.72)
        low_entity = self._clip01((0.65 - float(context.entity_match_ratio)) / 0.65)
        session_rejection = self._clip01(float(context.session_rejection_count) / 3.0)
        return self._clip01(
            0.30 * self._clip01(context.historical_false_positive_rate)
            + 0.25 * low_margin
            + 0.15 * self._clip01(context.candidate_entropy)
            + 0.10 * low_top1
            + 0.10 * low_family
            + 0.05 * low_entity
            + 0.05 * session_rejection
        )

    def learned_false_positive_risk(self, context: RLContext) -> float:
        """Return an online similarity risk learned from prior replay feedback.

        The model updates only after the policy receives reward feedback.  It
        does not inspect gold labels at decision time; it keeps compact
        centroids for contexts that produced unsafe injections and contexts that
        produced verified/accepted reuse.  Similarity to the false-positive
        centroid raises risk, while similarity to successful reuse dampens it.
        """
        if self.context_fp_count <= 0.0:
            return 0.0
        vector = self._normalized_context_vector(context)
        fp_similarity = self._cosine_similarity(vector, self.context_fp_centroid)
        safe_similarity = self._cosine_similarity(vector, self.context_safe_centroid) if self.context_safe_count > 0.0 else 0.0
        evidence_weight = self.context_fp_count / (self.context_fp_count + 2.0)
        residual_similarity = max(0.0, fp_similarity - 0.35 * safe_similarity)
        return self._clip01(self.learned_fp_risk_weight * evidence_weight * residual_similarity)

    def combined_safety_risk(self, context: RLContext) -> float:
        """Combine static contextual risk with online false-positive memory."""
        return max(self.contextual_safety_risk(context), self.learned_false_positive_risk(context))

    def _normalized_context_vector(self, context: RLContext) -> list[float]:
        return [
            self._clip01(context.top1_score),
            self._clip01(context.top2_score),
            self._clip01(context.score_margin),
            self._clip01(context.candidate_entropy),
            self._clip01(context.candidate_count / 5.0),
            self._clip01(context.family_confidence),
            self._clip01(context.entity_match_ratio),
            self._clip01(context.command_signature_match),
            self._clip01(context.path_signature_match),
            self._clip01(context.stack_signature_match),
            self._clip01(context.session_rejection_count / 3.0),
            self._clip01(context.historical_acceptance_rate),
            self._clip01(context.historical_false_positive_rate),
            self._clip01(context.estimated_latency_ms / 100.0),
            self._clip01(context.estimated_token_cost / 600.0),
            self._clip01(context.token_budget_remaining / 4000.0),
        ]

    def _contextual_features(self, context: RLContext) -> list[float]:
        """Return the lightweight realtime contextual-bandit feature vector.

        The vector is a bias term plus the normalized fixed-order RLContext
        values.  Scoring stays O(number_of_actions * 17), with no matrix solve
        or external dependency, so the full policy can run in the runtime
        controller path without the LinUCB cost profile.
        """
        return [1.0, *self._normalized_context_vector(context)]

    @staticmethod
    def _dot_dense(weights: list[float], features: list[float]) -> float:
        return sum(weight * feature for weight, feature in zip(weights, features))

    @staticmethod
    def _sigmoid(value: float) -> float:
        if value >= 40.0:
            return 1.0
        if value <= -40.0:
            return 0.0
        return 1.0 / (1.0 + math.exp(-value))

    def contextual_action_value(self, action_key: str, context: RLContext) -> float:
        """Predict normalized reward for an action in the current context."""
        weights = self.context_reward_weights.get(action_key)
        if weights is None:
            return 0.0
        return math.tanh(self._dot_dense(weights, self._contextual_features(context)))

    def contextual_action_risk(self, action_key: str, context: RLContext) -> float:
        """Predict action-specific false-positive risk from online feedback."""
        if self.context_update_counts.get(action_key, 0) <= 0:
            return 0.0
        weights = self.context_risk_weights.get(action_key)
        if weights is None:
            return 0.0
        return self._clip01(self._sigmoid(self._dot_dense(weights, self._contextual_features(context))))

    @staticmethod
    def _cosine_similarity(left: list[float], right: list[float]) -> float:
        numerator = sum(a * b for a, b in zip(left, right))
        left_norm = math.sqrt(sum(a * a for a in left))
        right_norm = math.sqrt(sum(b * b for b in right))
        if left_norm <= 0.0 or right_norm <= 0.0:
            return 0.0
        return max(0.0, min(1.0, numerator / (left_norm * right_norm)))

    def _update_context_centroid(self, *, unsafe: bool, context: RLContext) -> None:
        vector = self._normalized_context_vector(context)
        if unsafe:
            self.context_fp_count += 1.0
            count = self.context_fp_count
            self.context_fp_centroid = [
                old + (new - old) / count for old, new in zip(self.context_fp_centroid, vector)
            ]
            return
        self.context_safe_count += 1.0
        count = self.context_safe_count
        self.context_safe_centroid = [
            old + (new - old) / count for old, new in zip(self.context_safe_centroid, vector)
        ]

    def _update_contextual_models(self, action_key: str, context: RLContext, reward: RewardComponents, outcome: str) -> None:
        """Update lightweight online contextual reward and FP-risk models."""
        features = self._contextual_features(context)
        learning_rate = self.contextual_learning_rate

        reward_weights = self.context_reward_weights.setdefault(action_key, [0.0 for _ in features])
        reward_target = math.tanh(float(reward.total_reward) / self.contextual_reward_scale)
        reward_prediction = math.tanh(self._dot_dense(reward_weights, features))
        reward_error = reward_target - reward_prediction
        for idx, feature in enumerate(features):
            reward_weights[idx] = (1.0 - learning_rate * self.contextual_l2) * reward_weights[idx] + learning_rate * reward_error * feature

        risk_weights = self.context_risk_weights.setdefault(action_key, [0.0 for _ in features])
        risk_target = 1.0 if outcome == "false_positive" else 0.0
        risk_prediction = self._sigmoid(self._dot_dense(risk_weights, features))
        risk_error = risk_target - risk_prediction
        for idx, feature in enumerate(features):
            risk_weights[idx] = (1.0 - learning_rate * self.contextual_l2) * risk_weights[idx] + learning_rate * risk_error * feature
        self.context_update_counts[action_key] = self.context_update_counts.get(action_key, 0) + 1

    def _should_safety_abstain(self, context: RLContext) -> bool:
        """Hard safety override for low-margin contexts with FP history.

        The threshold intentionally keys off observable ambiguity plus prior
        false-positive history.  It does not inspect replay gold labels, and it
        prevents the policy from needing several harmful updates before it stops
        injecting in an obviously risky cluster.
        """
        return (
            (
                float(context.score_margin) <= self.safety_margin_threshold
                and float(context.historical_false_positive_rate) >= self.safety_fp_threshold
            )
            or (
                float(context.candidate_entropy) >= self.entropy_safety_threshold
                and float(context.historical_false_positive_rate) >= self.entropy_fp_threshold
                and float(context.score_margin) <= self.entropy_margin_threshold
            )
            or (
                self.learned_false_positive_risk(context) >= self.learned_fp_similarity_threshold
                and self.contextual_confidence(context) <= 0.70
            )
        )

    @staticmethod
    def _mean(successes: dict[str, float], failures: dict[str, float], action_key: str) -> float:
        success = successes.get(action_key, 1.0)
        failure = failures.get(action_key, 1.0)
        return success / (success + failure)

    def quality_mean(self, action_key: str) -> float:
        return self._mean(self.quality_success, self.quality_failure, action_key)

    def adoption_mean(self, action_key: str) -> float:
        return self._mean(self.adoption_success, self.adoption_failure, action_key)

    def false_positive_mean(self, action_key: str) -> float:
        return self._mean(self.fp_success, self.fp_failure, action_key)

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        action_key = decision.action_key
        validate_action(action_key)
        outcome = _reward_outcome(reward, action_key)
        if outcome == "fix_verified":
            self.quality_success[action_key] += 1.0
            self.adoption_success[action_key] += 1.0
            self.fp_failure[action_key] += 1.0
        elif outcome == "candidate_accepted":
            self.adoption_success[action_key] += 1.0
            self.quality_success[action_key] += 1.0
            self.fp_failure[action_key] += 1.0
        elif outcome == "false_positive":
            self.fp_success[action_key] += 1.0
            self.quality_failure[action_key] += 1.0
            self.adoption_failure[action_key] += 1.0
            self._update_context_centroid(unsafe=True, context=decision.context)
        elif outcome == "candidate_rejected":
            self.adoption_failure[action_key] += 1.0
            self.quality_failure[action_key] += 1.0
        elif outcome == "correct_abstain":
            self.quality_success[action_key] += 1.0
        elif outcome == "wrong_abstain":
            self.quality_failure[action_key] += 1.0
        else:
            self.adoption_failure[action_key] += 0.25
        if outcome in {"fix_verified", "candidate_accepted"}:
            self._update_context_centroid(unsafe=False, context=decision.context)
        self._update_contextual_models(action_key, decision.context, reward, outcome)

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_name": self.policy_name,
            "rho": self.rho,
            "mu": self.mu,
            "lambda_cost": self.lambda_cost,
            "context_weight": self.context_weight,
            "safety_risk_weight": self.safety_risk_weight,
            "abstention_bias": self.abstention_bias,
            "safety_margin_threshold": self.safety_margin_threshold,
            "safety_fp_threshold": self.safety_fp_threshold,
            "entropy_safety_threshold": self.entropy_safety_threshold,
            "entropy_fp_threshold": self.entropy_fp_threshold,
            "entropy_margin_threshold": self.entropy_margin_threshold,
            "learned_fp_risk_weight": self.learned_fp_risk_weight,
            "learned_fp_similarity_threshold": self.learned_fp_similarity_threshold,
            "contextual_model_weight": self.contextual_model_weight,
            "contextual_risk_model_weight": self.contextual_risk_model_weight,
            "contextual_learning_rate": self.contextual_learning_rate,
            "contextual_l2": self.contextual_l2,
            "contextual_reward_scale": self.contextual_reward_scale,
            "theoretical_exploration_weight": self.theoretical_exploration_weight,
            "risk_confidence_penalty_weight": self.risk_confidence_penalty_weight,
            "rl_safety_bypass_enabled": self.rl_safety_bypass_enabled,
            "rl_trust_min_updates": self.rl_trust_min_updates,
            "rl_trust_value_threshold": self.rl_trust_value_threshold,
            "rl_trust_risk_threshold": self.rl_trust_risk_threshold,
            "rl_trust_confidence_threshold": self.rl_trust_confidence_threshold,
            "rl_trust_margin": self.rl_trust_margin,
            "seed": self.seed,
            "quality_success": dict(self.quality_success),
            "quality_failure": dict(self.quality_failure),
            "adoption_success": dict(self.adoption_success),
            "adoption_failure": dict(self.adoption_failure),
            "fp_success": dict(self.fp_success),
            "fp_failure": dict(self.fp_failure),
            "context_fp_count": self.context_fp_count,
            "context_safe_count": self.context_safe_count,
            "context_fp_centroid": list(self.context_fp_centroid),
            "context_safe_centroid": list(self.context_safe_centroid),
            "context_reward_weights": deepcopy(self.context_reward_weights),
            "context_risk_weights": deepcopy(self.context_risk_weights),
            "context_update_counts": dict(self.context_update_counts),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Any:
        seed = data.get("seed") if isinstance(data.get("seed"), int) else None
        policy = cls(
            rho=_safe_float(data.get("rho"), 0.5),
            mu=_safe_float(data.get("mu"), 2.0),
            lambda_cost=_safe_float(data.get("lambda_cost"), 0.1),
            context_weight=_safe_float(data.get("context_weight"), 0.45),
            safety_risk_weight=_safe_float(data.get("safety_risk_weight"), 1.25),
            abstention_bias=_safe_float(data.get("abstention_bias"), 0.75),
            safety_margin_threshold=_safe_float(data.get("safety_margin_threshold"), 0.03),
            safety_fp_threshold=_safe_float(data.get("safety_fp_threshold"), 0.10),
            entropy_safety_threshold=_safe_float(data.get("entropy_safety_threshold"), 0.75),
            entropy_fp_threshold=_safe_float(data.get("entropy_fp_threshold"), 0.14),
            entropy_margin_threshold=_safe_float(data.get("entropy_margin_threshold"), 0.12),
            learned_fp_risk_weight=_safe_float(data.get("learned_fp_risk_weight"), 0.50),
            learned_fp_similarity_threshold=_safe_float(data.get("learned_fp_similarity_threshold"), 0.35),
            contextual_model_weight=_safe_float(data.get("contextual_model_weight"), 0.20),
            contextual_risk_model_weight=_safe_float(data.get("contextual_risk_model_weight"), 0.25),
            contextual_learning_rate=_safe_float(data.get("contextual_learning_rate"), 0.05),
            contextual_l2=_safe_float(data.get("contextual_l2"), 0.001),
            contextual_reward_scale=_safe_float(data.get("contextual_reward_scale"), 10.0),
            theoretical_exploration_weight=_safe_float(data.get("theoretical_exploration_weight"), 0.03),
            risk_confidence_penalty_weight=_safe_float(data.get("risk_confidence_penalty_weight"), 0.04),
            rl_safety_bypass_enabled=_safe_bool(data.get("rl_safety_bypass_enabled"), True),
            rl_trust_min_updates=_safe_int(data.get("rl_trust_min_updates"), 2),
            rl_trust_value_threshold=_safe_float(data.get("rl_trust_value_threshold"), 0.08),
            rl_trust_risk_threshold=_safe_float(data.get("rl_trust_risk_threshold"), 0.45),
            rl_trust_confidence_threshold=_safe_float(data.get("rl_trust_confidence_threshold"), 0.45),
            rl_trust_margin=_safe_float(data.get("rl_trust_margin"), 0.02),
            seed=seed,
        )
        policy.quality_success.update(_as_float_dict(data.get("quality_success")))
        policy.quality_failure.update(_as_float_dict(data.get("quality_failure")))
        policy.adoption_success.update(_as_float_dict(data.get("adoption_success")))
        policy.adoption_failure.update(_as_float_dict(data.get("adoption_failure")))
        policy.fp_success.update(_as_float_dict(data.get("fp_success")))
        policy.fp_failure.update(_as_float_dict(data.get("fp_failure")))
        policy.context_fp_count = _safe_float(data.get("context_fp_count"), 0.0)
        policy.context_safe_count = _safe_float(data.get("context_safe_count"), 0.0)
        raw_fp_centroid = data.get("context_fp_centroid")
        if isinstance(raw_fp_centroid, list) and len(raw_fp_centroid) == 16:
            policy.context_fp_centroid = [_safe_float(value) for value in raw_fp_centroid]
        raw_safe_centroid = data.get("context_safe_centroid")
        if isinstance(raw_safe_centroid, list) and len(raw_safe_centroid) == 16:
            policy.context_safe_centroid = [_safe_float(value) for value in raw_safe_centroid]
        if isinstance(data.get("context_reward_weights"), dict):
            policy.context_reward_weights.update(
                {
                    str(key): [_safe_float(cell) for cell in value]
                    for key, value in data["context_reward_weights"].items()
                    if isinstance(value, list) and len(value) == 17
                }
            )
        if isinstance(data.get("context_risk_weights"), dict):
            policy.context_risk_weights.update(
                {
                    str(key): [_safe_float(cell) for cell in value]
                    for key, value in data["context_risk_weights"].items()
                    if isinstance(value, list) and len(value) == 17
                }
            )
        policy.context_update_counts.update(_as_int_dict(data.get("context_update_counts")))
        return policy

    def reset(self, seed: int | None = None) -> None:
        if seed is not None:
            self.seed = seed
        self._rng = random.Random(self.seed)
        self.quality_success = {action: 1.0 for action in _known_actions()}
        self.quality_failure = {action: 1.0 for action in _known_actions()}
        self.adoption_success = {action: 1.0 for action in _known_actions()}
        self.adoption_failure = {action: 1.0 for action in _known_actions()}
        self.fp_success = {action: 1.0 for action in _known_actions()}
        self.fp_failure = {action: 1.0 for action in _known_actions()}
        self.context_fp_count = 0.0
        self.context_safe_count = 0.0
        self.context_fp_centroid = [0.0 for _ in range(16)]
        self.context_safe_centroid = [0.0 for _ in range(16)]
        self.context_reward_weights = {action: [0.0 for _ in range(17)] for action in _known_actions()}
        self.context_risk_weights = {action: [0.0 for _ in range(17)] for action in _known_actions()}
        self.context_update_counts = {action: 0 for action in _known_actions()}


Vector = list[float]
Matrix = list[list[float]]


def _identity(dimension: int) -> Matrix:
    return [[1.0 if row == col else 0.0 for col in range(dimension)] for row in range(dimension)]


def _zeros(dimension: int) -> Vector:
    return [0.0 for _ in range(dimension)]


def _dot(left: Vector, right: Vector) -> float:
    return sum(a * b for a, b in zip(left, right))


def _mat_vec(matrix: Matrix, vector: Vector) -> Vector:
    return [_dot(row, vector) for row in matrix]


def _solve_linear_system(matrix: Matrix, vector: Vector) -> Vector:
    """Solve Ax=b with Gauss-Jordan elimination for small dense matrices."""
    n = len(vector)
    augmented = [list(matrix[row]) + [float(vector[row])] for row in range(n)]
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda row: abs(augmented[row][col]))
        pivot = augmented[pivot_row][col]
        if abs(pivot) < 1e-12:
            pivot = 1e-12
            augmented[pivot_row][col] = pivot
        if pivot_row != col:
            augmented[col], augmented[pivot_row] = augmented[pivot_row], augmented[col]
        pivot = augmented[col][col]
        augmented[col] = [value / pivot for value in augmented[col]]
        for row in range(n):
            if row == col:
                continue
            factor = augmented[row][col]
            if factor == 0.0:
                continue
            augmented[row] = [value - factor * augmented[col][idx] for idx, value in enumerate(augmented[row])]
    return [augmented[row][-1] for row in range(n)]


class LinUCBPolicy:
    """Contextual LinUCB baseline over ``RLContext.to_vector()`` features."""

    policy_name = "linucb"

    def __init__(self, c: float = 1.0, risk_penalty: float = 0.0, dimension: int = 16) -> None:
        self.c = float(c)
        self.risk_penalty = float(risk_penalty)
        self.dimension = int(dimension)
        self.A: dict[str, Matrix] = {action: _identity(self.dimension) for action in _known_actions()}
        self.b: dict[str, Vector] = {action: _zeros(self.dimension) for action in _known_actions()}
        self.counts: dict[str, int] = {action: 0 for action in _known_actions()}

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        available = _validated_available_actions(available_actions)
        z = self._context_vector(context)
        action_scores = {action_key: self._score_action(action_key, z, context) for action_key in available}
        selected = _choose_max(action_scores, available)
        return _make_decision(
            policy_name=self.policy_name,
            selected_action=selected,
            context=context,
            action_scores=action_scores,
            risk_estimate=float(context.historical_false_positive_rate),
            reason="linucb-contextual-bound",
            extra_metadata={"c": self.c, "risk_penalty": self.risk_penalty, "counts": dict(self.counts)},
        )

    def _context_vector(self, context: RLContext) -> Vector:
        vector = context.to_vector()
        if len(vector) != self.dimension:
            raise ValueError(f"LinUCBPolicy expected dimension {self.dimension}, got {len(vector)}")
        return vector

    def _score_action(self, action_key: str, z: Vector, context: RLContext) -> float:
        theta = _solve_linear_system(self.A[action_key], self.b[action_key])
        a_inv_z = _solve_linear_system(self.A[action_key], z)
        uncertainty = math.sqrt(max(_dot(z, a_inv_z), 0.0))
        penalty = self.risk_penalty * max(float(context.historical_false_positive_rate), 0.0)
        return _dot(theta, z) + self.c * uncertainty - penalty

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        action_key = decision.action_key
        validate_action(action_key)
        z = self._context_vector(decision.context)
        matrix = self.A[action_key]
        for row in range(self.dimension):
            for col in range(self.dimension):
                matrix[row][col] += z[row] * z[col]
        vector = self.b[action_key]
        for idx in range(self.dimension):
            vector[idx] += float(reward.total_reward) * z[idx]
        self.counts[action_key] = self.counts.get(action_key, 0) + 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_name": self.policy_name,
            "c": self.c,
            "risk_penalty": self.risk_penalty,
            "dimension": self.dimension,
            "A": deepcopy(self.A),
            "b": deepcopy(self.b),
            "counts": dict(self.counts),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Any:
        policy = cls(
            c=_safe_float(data.get("c"), 1.0),
            risk_penalty=_safe_float(data.get("risk_penalty"), 0.0),
            dimension=_safe_int(data.get("dimension"), 16),
        )
        if isinstance(data.get("A"), dict):
            policy.A = {str(key): [[_safe_float(cell) for cell in row] for row in value] for key, value in data["A"].items() if isinstance(value, list)}
        if isinstance(data.get("b"), dict):
            policy.b = {str(key): [_safe_float(cell) for cell in value] for key, value in data["b"].items() if isinstance(value, list)}
        policy.counts.update(_as_int_dict(data.get("counts")))
        return policy

    def reset(self, seed: int | None = None) -> None:
        self.A = {action: _identity(self.dimension) for action in _known_actions()}
        self.b = {action: _zeros(self.dimension) for action in _known_actions()}
        self.counts = {action: 0 for action in _known_actions()}


class OracleUpperBoundPolicy:
    """Offline upper-bound policy guarded against production use.

    This policy may inspect gold labels in ``decision_metadata`` supplied by an
    experiment harness.  It is therefore valid only when ``experiment_mode=True``
    and must never be wired into production retrieval control.
    """

    policy_name = "oracle_upper_bound"

    def __init__(self, experiment_mode: bool = False) -> None:
        self.experiment_mode = bool(experiment_mode)

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        available = _validated_available_actions(available_actions)
        metadata = getattr(self, "decision_metadata", {})
        if not isinstance(metadata, dict):
            metadata = {}
        expected_decision = str(metadata.get("expected_decision", ""))
        gold_memory_id = metadata.get("gold_memory_id")
        selected = self._select_from_metadata(available, expected_decision, gold_memory_id)
        action_scores = {action_key: 0.0 for action_key in available}
        action_scores[selected] = 1.0
        return _make_decision(
            policy_name=self.policy_name,
            selected_action=selected,
            context=context,
            action_scores=action_scores,
            reason="oracle-gold-label",
            extra_metadata={
                "experiment_mode": self.experiment_mode,
                "production_guard": "offline benchmark only; requires explicit experiment_mode flag",
                "expected_decision": expected_decision,
                "gold_memory_id": gold_memory_id,
            },
        )

    def select_action_with_metadata(
        self,
        context: RLContext,
        available_actions: list[str],
        metadata: dict[str, Any],
    ) -> PolicyDecision:
        self.decision_metadata = dict(metadata)
        try:
            return self.select_action(context, available_actions)
        finally:
            self.decision_metadata = {}

    def _select_from_metadata(self, available: list[str], expected_decision: str, gold_memory_id: Any) -> str:
        if not self.experiment_mode:
            return "abstain" if "abstain" in available else available[0]
        if expected_decision == "abstain" and "abstain" in available:
            return "abstain"
        if expected_decision in available:
            return expected_decision
        if gold_memory_id is not None:
            for action_key in ("top1_resolution", "high_precision_retrieval", "top3_summary", "high_recall_retrieval"):
                if action_key in available:
                    return action_key
        return "abstain" if "abstain" in available else available[0]

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"policy_name": self.policy_name, "experiment_mode": self.experiment_mode}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Any:
        return cls(experiment_mode=bool(data.get("experiment_mode", False)))

    def reset(self, seed: int | None = None) -> None:
        self.decision_metadata = {}


__all__ = [
    "DEFAULT_STATIC_PRIORITY",
    "MemoryPolicy",
    "StaticPolicy",
    "StaticAbstentionPolicy",
    "EpsilonGreedyPolicy",
    "UCB1Policy",
    "ThompsonPolicy",
    "RiskSensitiveThompsonPolicy",
    "LinUCBPolicy",
    "OracleUpperBoundPolicy",
]
