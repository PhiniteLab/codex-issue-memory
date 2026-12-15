"""Typed reinforcement-learning core models for memory retrieval control."""

from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Mapping
from typing import Any

_CONTEXT_FIELDS: tuple[str, ...] = (
    "top1_score",
    "top2_score",
    "score_margin",
    "candidate_entropy",
    "candidate_count",
    "family_confidence",
    "entity_match_ratio",
    "command_signature_match",
    "path_signature_match",
    "stack_signature_match",
    "session_rejection_count",
    "historical_acceptance_rate",
    "historical_false_positive_rate",
    "estimated_latency_ms",
    "estimated_token_cost",
    "token_budget_remaining",
)


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@dataclass(slots=True)
class RLContext:
    """Fixed-order numeric state vector for RSCB-MC policy decisions."""

    top1_score: float
    top2_score: float
    score_margin: float
    candidate_entropy: float
    candidate_count: float
    family_confidence: float
    entity_match_ratio: float
    command_signature_match: float
    path_signature_match: float
    stack_signature_match: float
    session_rejection_count: float
    historical_acceptance_rate: float
    historical_false_positive_rate: float
    estimated_latency_ms: float
    estimated_token_cost: float
    token_budget_remaining: float

    def to_vector(self) -> list[float]:
        """Return the context in the prompt-defined feature order."""
        return [float(getattr(self, field_name)) for field_name in _CONTEXT_FIELDS]

    def to_dict(self) -> dict[str, float]:
        """Return a JSON-serializable dictionary in the fixed feature order."""
        return {field_name: float(getattr(self, field_name)) for field_name in _CONTEXT_FIELDS}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> "RLContext":
        """Build a context from a permissive object dictionary using safe float parsing."""
        return cls(**{field_name: _safe_float(data.get(field_name)) for field_name in _CONTEXT_FIELDS})


@dataclass(frozen=True, slots=True)
class RewardConfig:
    """Linear reward weights for policy-feedback outcomes."""

    alpha: float = 2.0
    beta: float = 1.0
    kappa: float = 0.5
    gamma: float = 4.0
    delta: float = 1.0
    eta: float = 0.001
    lambda_token: float = 0.01


@dataclass(frozen=True, slots=True)
class RewardComponents:
    """Signed reward decomposition for one transition."""

    verified_fix_reward: float
    accepted_reward: float
    correct_abstain_reward: float
    false_positive_penalty: float
    rejected_penalty: float
    latency_penalty: float
    token_penalty: float
    total_reward: float


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """Selected policy action and its deterministic decision evidence."""

    action_key: str
    context: RLContext
    score: float = 0.0
    reason: str = ""
    metadata: dict[str, object] = field(default_factory=dict)

    @property
    def policy_name(self) -> str:
        """Return the producing policy name for Stage 03 comparison reports."""
        return str(self.metadata.get("policy_name", ""))

    @property
    def selected_action(self) -> str:
        """Return the selected action while preserving the Stage 02 ``action_key`` API."""
        return self.action_key

    @property
    def action_scores(self) -> dict[str, float]:
        """Return per-action scores recorded by the selecting policy."""
        raw_scores = self.metadata.get("action_scores", {})
        if not isinstance(raw_scores, dict):
            return {}
        scores: dict[str, float] = {}
        for key, value in raw_scores.items():
            scores[str(key)] = _safe_float(value)
        return scores

    @property
    def context_vector(self) -> list[float]:
        """Return the fixed-order numeric context vector."""
        return self.context.to_vector()

    @property
    def risk_estimate(self) -> float:
        """Return the policy's estimated false-positive or decision risk."""
        return _safe_float(self.metadata.get("risk_estimate"))

    @property
    def selected_score(self) -> float:
        """Return the scalar score attached to the selected action."""
        return float(self.score)


@dataclass(frozen=True, slots=True)
class ReplayEvent:
    """Offline replay record used to rebuild context and reward signals."""

    event_id: str
    context: RLContext | None = None
    candidate_scores: tuple[object, ...] = ()
    action_key: str = "no_memory"
    feedback_type: str = "implicit_ignore"
    latency_ms: float = 0.0
    token_cost: float = 0.0
    token_budget_remaining: float = 0.0
    family_confidence: float = 0.0
    entity_match_ratio: float = 0.0
    command_signature_match: float = 0.0
    path_signature_match: float = 0.0
    stack_signature_match: float = 0.0
    session_rejection_count: float = 0.0
    historical_acceptance_rate: float = 0.0
    historical_false_positive_rate: float = 0.0
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PolicyMetrics:
    """Aggregate counters for reproducible policy evaluation."""

    episode_count: int = 0
    decision_count: int = 0
    accepted_count: int = 0
    verified_fix_count: int = 0
    false_positive_count: int = 0
    abstention_count: int = 0
    total_reward: float = 0.0
    mean_reward: float = 0.0


@dataclass(frozen=True, slots=True)
class MemoryActionOutput:
    """Runtime output associated with one memory-control action."""

    action_key: str
    injected_text: str = ""
    selected_candidate_ids: tuple[str, ...] = ()
    token_cost: float = 0.0
    latency_ms: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)
    should_inject_memory: bool = False
    should_abstain: bool = False
    should_ask_feedback: bool = False
    safety_notes: tuple[str, ...] = ()

    @property
    def selected_action(self) -> str:
        """Return the selected action while preserving the Stage 02 field layout."""
        return self.action_key

    @property
    def injected_memory_ids(self) -> tuple[str, ...]:
        """Return the injected memory identifiers using the Stage 04 field name."""
        return self.selected_candidate_ids

    @property
    def memory_payload(self) -> str:
        """Return the payload associated with the action using the Stage 04 field name."""
        return self.injected_text

    @property
    def estimated_token_cost(self) -> float:
        """Return the estimated token cost using the Stage 04 field name."""
        return float(self.token_cost)


@dataclass(frozen=True, slots=True)
class EpisodeResult:
    """Replay/evaluation result for one deterministic episode."""

    episode_id: str
    decisions: tuple[PolicyDecision, ...] = ()
    rewards: tuple[RewardComponents, ...] = ()
    metrics: PolicyMetrics = field(default_factory=PolicyMetrics)
    total_reward: float = 0.0
    decision: PolicyDecision | None = None
    output: MemoryActionOutput | None = None
    reward_components: RewardComponents | None = None
    updated_policy_state: dict[str, Any] = field(default_factory=dict)


__all__ = [
    "RLContext",
    "RewardConfig",
    "RewardComponents",
    "PolicyDecision",
    "ReplayEvent",
    "PolicyMetrics",
    "MemoryActionOutput",
    "EpisodeResult",
]
