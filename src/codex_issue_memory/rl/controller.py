"""Deterministic RSCB-MC controller for memory-action selection and feedback updates."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .actions import get_action_metadata, validate_action
from .policies import MemoryPolicy
from .rewards import FEEDBACK_TYPES, compute_reward, default_reward_config
from .risk_sensitive import RiskSensitiveThompsonPolicy
from .types import (
    EpisodeResult,
    MemoryActionOutput,
    PolicyDecision,
    PolicyMetrics,
    RLContext,
    RewardComponents,
    RewardConfig,
)


@dataclass(frozen=True, slots=True)
class _NormalizedCandidate:
    candidate_id: str
    text: str
    score: float
    raw: object


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class RiskSensitiveMemoryController:
    """Controller that turns policy actions into deterministic memory outputs."""

    def __init__(
        self,
        policy: MemoryPolicy | None = None,
        *,
        reward_config: RewardConfig | None = None,
        precision_top1_threshold: float = 0.8,
        precision_margin_threshold: float = 0.15,
        top3_summary_limit: int = 3,
        high_recall_limit: int = 5,
    ) -> None:
        self.policy = policy or RiskSensitiveThompsonPolicy()
        self.reward_config = reward_config or default_reward_config()
        self.precision_top1_threshold = float(precision_top1_threshold)
        self.precision_margin_threshold = float(precision_margin_threshold)
        self.top3_summary_limit = max(1, int(top3_summary_limit))
        self.high_recall_limit = max(2, int(high_recall_limit))

    def determine_available_actions(
        self,
        candidates: Sequence[object],
        available_actions: Sequence[str] | None = None,
    ) -> list[str]:
        """Return the valid action set for the supplied candidate count."""
        candidate_count = len(candidates)
        computed = self._default_available_actions(candidate_count)
        if available_actions is None:
            return computed
        requested: list[str] = []
        for action_key in available_actions:
            normalized_action = str(action_key)
            validate_action(normalized_action)
            if normalized_action not in requested:
                requested.append(normalized_action)
        filtered = [action_key for action_key in requested if action_key in computed]
        return filtered or computed

    def decide(
        self,
        context: RLContext,
        candidates: Sequence[object],
        available_actions: Sequence[str] | None = None,
    ) -> PolicyDecision:
        """Select one action using the configured policy over the valid action set."""
        normalized_candidates = self._normalize_candidates(candidates)
        valid_actions = self.determine_available_actions(normalized_candidates, available_actions)
        decision = self.policy.select_action(context, valid_actions)
        metadata = dict(decision.metadata)
        metadata.update(
            {
                "available_actions": list(valid_actions),
                "candidate_count": len(normalized_candidates),
                "candidate_ids": [candidate.candidate_id for candidate in normalized_candidates],
            }
        )
        return PolicyDecision(
            action_key=decision.action_key,
            context=decision.context,
            score=decision.score,
            reason=decision.reason,
            metadata=metadata,
        )

    def apply_action(
        self,
        decision: PolicyDecision,
        candidates: Sequence[object],
    ) -> MemoryActionOutput:
        """Turn a policy decision into deterministic memory injection or abstention output."""
        normalized_candidates = self._normalize_candidates(candidates)
        action_key = decision.action_key
        validate_action(action_key)

        if action_key == "no_memory":
            return self._make_output(action_key, behavior_action="no_memory")
        if action_key == "abstain":
            return self._make_output(
                action_key,
                behavior_action="abstain",
                should_abstain=True,
                safety_notes=("controller abstained because reuse evidence was treated as unsafe",),
            )
        if action_key == "ask_feedback":
            return self._make_output(
                action_key,
                behavior_action="ask_feedback",
                payload=self._feedback_request(normalized_candidates),
                should_ask_feedback=True,
                safety_notes=("clarifying feedback requested before memory reuse",),
            )
        if not normalized_candidates:
            return self._make_output(
                action_key,
                behavior_action="abstain",
                should_abstain=True,
                safety_notes=("selected action requires candidates but none were available",),
                metadata={"fallback_behavior": "abstain"},
            )
        if action_key == "top1_resolution":
            top_candidate = normalized_candidates[0]
            return self._make_output(
                action_key,
                behavior_action="top1_resolution",
                payload=top_candidate.text,
                injected_ids=(top_candidate.candidate_id,),
                should_inject_memory=True,
            )
        if action_key == "top3_summary":
            selected = normalized_candidates[: self.top3_summary_limit]
            return self._make_output(
                action_key,
                behavior_action="top3_summary",
                payload=self._summarize_candidates(selected, header="Top candidate resolutions"),
                injected_ids=tuple(candidate.candidate_id for candidate in selected),
                should_inject_memory=True,
            )
        if action_key == "high_precision_retrieval":
            top_candidate = normalized_candidates[0]
            trusted_rl_injection = self._is_trusted_rl_injection(decision)
            if trusted_rl_injection or self._passes_precision_gate(decision.context, top_candidate):
                safety_notes = (
                    "trusted RL policy bypassed the static precision gate after online contextual evidence",
                ) if trusted_rl_injection else ("high-precision gate passed on confidence and margin",)
                return self._make_output(
                    action_key,
                    behavior_action="high_precision_retrieval",
                    payload=top_candidate.text,
                    injected_ids=(top_candidate.candidate_id,),
                    should_inject_memory=True,
                    safety_notes=safety_notes,
                    metadata={"trusted_rl_injection": True} if trusted_rl_injection else None,
                )
            return self._make_output(
                action_key,
                behavior_action="abstain",
                should_abstain=True,
                safety_notes=(
                    "high-precision retrieval abstained because confidence or score margin was below threshold",
                ),
                metadata={
                    "fallback_behavior": "abstain",
                    "precision_top1_threshold": self.precision_top1_threshold,
                    "precision_margin_threshold": self.precision_margin_threshold,
                },
            )
        if action_key == "high_recall_retrieval":
            selected = normalized_candidates[: self.high_recall_limit]
            safety_notes = self._high_recall_safety_notes(decision.context, normalized_candidates)
            return self._make_output(
                action_key,
                behavior_action="high_recall_retrieval",
                payload=self._summarize_candidates(selected, header="Broad memory evidence"),
                injected_ids=tuple(candidate.candidate_id for candidate in selected),
                should_inject_memory=True,
                safety_notes=safety_notes,
            )
        return self._make_output(
            action_key,
            behavior_action="abstain",
            should_abstain=True,
            safety_notes=("unsupported controller action fallback",),
            metadata={"fallback_behavior": "abstain"},
        )

    def update_from_feedback(
        self,
        decision: PolicyDecision,
        feedback_type: str,
        latency_ms: float,
        token_cost: float,
        is_correct_abstain: bool = False,
    ) -> RewardComponents:
        """Compute reward components and update the underlying policy state."""
        normalized_feedback = self._normalize_feedback_type(
            decision.action_key,
            feedback_type,
            is_correct_abstain=is_correct_abstain,
        )
        reward = compute_reward(
            normalized_feedback,
            latency_cost=latency_ms,
            token_cost=token_cost,
            config=self.reward_config,
        )
        self.policy.update(decision, reward)
        return reward

    def run_episode(
        self,
        context: RLContext,
        candidates: Sequence[object],
        feedback_type: str | None = None,
    ) -> EpisodeResult:
        """Run one controller episode, optionally including policy feedback."""
        normalized_candidates = self._normalize_candidates(candidates)
        decision = self.decide(context, normalized_candidates)
        output = self.apply_action(decision, normalized_candidates)
        reward_components: RewardComponents | None = None
        rewards: tuple[RewardComponents, ...] = ()
        total_reward = 0.0
        if feedback_type is not None:
            reward_components = self.update_from_feedback(
                decision,
                feedback_type,
                latency_ms=output.latency_ms,
                token_cost=output.token_cost,
                is_correct_abstain=feedback_type == "correct_abstain",
            )
            rewards = (reward_components,)
            total_reward = float(reward_components.total_reward)
        metrics = self._build_metrics(output, reward_components, total_reward)
        episode_id = f"{decision.action_key}:{len(normalized_candidates)}"
        return EpisodeResult(
            episode_id=episode_id,
            decisions=(decision,),
            rewards=rewards,
            metrics=metrics,
            total_reward=total_reward,
            decision=decision,
            output=output,
            reward_components=reward_components,
            updated_policy_state=self.policy.to_dict(),
        )

    def _default_available_actions(self, candidate_count: int) -> list[str]:
        if candidate_count <= 0:
            return ["no_memory", "abstain", "ask_feedback"]
        actions = ["top1_resolution"]
        if candidate_count >= 3:
            actions.append("top3_summary")
        actions.append("high_precision_retrieval")
        if candidate_count > 1:
            actions.append("high_recall_retrieval")
        actions.extend(["no_memory", "abstain", "ask_feedback"])
        return actions

    def _normalize_candidates(self, candidates: Sequence[object]) -> list[_NormalizedCandidate]:
        normalized: list[_NormalizedCandidate] = []
        for index, candidate in enumerate(candidates):
            candidate_id = self._candidate_value(candidate, ("memory_id", "id", "candidate_id"))
            text = self._candidate_value(candidate, ("textual_resolution", "resolution", "summary", "text"))
            score = _safe_float(
                self._candidate_value(candidate, ("score", "final_score", "retrieval_score")),
                0.0,
            )
            normalized.append(
                _NormalizedCandidate(
                    candidate_id=str(candidate_id) if candidate_id is not None else f"candidate_{index}",
                    text=self._normalized_text(text, fallback_id=index),
                    score=score,
                    raw=candidate,
                )
            )
        return sorted(
            normalized,
            key=lambda item: (-item.score, item.candidate_id),
        )

    @staticmethod
    def _candidate_value(candidate: object, keys: tuple[str, ...]) -> object | None:
        if isinstance(candidate, Mapping):
            for key in keys:
                if key in candidate:
                    return candidate[key]
            return None
        for key in keys:
            value = getattr(candidate, key, None)
            if value is not None:
                return value
        return None

    @staticmethod
    def _normalized_text(value: object | None, fallback_id: int) -> str:
        text = "" if value is None else str(value).strip()
        return text or f"Candidate {fallback_id} has no textual resolution."

    def _passes_precision_gate(self, context: RLContext, candidate: _NormalizedCandidate) -> bool:
        return (
            bool(candidate.text)
            and float(context.top1_score) >= self.precision_top1_threshold
            and float(context.score_margin) >= self.precision_margin_threshold
        )

    @staticmethod
    def _is_trusted_rl_injection(decision: PolicyDecision) -> bool:
        trusted = decision.metadata.get("trusted_rl_injection")
        policy_name = str(decision.metadata.get("policy_name", ""))
        if policy_name not in {"risk_sensitive_thompson", "full_rscb_mc"}:
            return False
        return bool(trusted == decision.action_key or trusted is True)

    def _summarize_candidates(
        self,
        candidates: Sequence[_NormalizedCandidate],
        *,
        header: str,
    ) -> str:
        lines = [f"{header}:"]
        for candidate in candidates:
            lines.append(
                f"- {candidate.candidate_id} (score={candidate.score:.3f}): {self._compact_text(candidate.text)}"
            )
        return "\n".join(lines)

    @staticmethod
    def _compact_text(text: str, max_length: int = 200) -> str:
        collapsed = " ".join(text.split())
        if len(collapsed) <= max_length:
            return collapsed
        return f"{collapsed[: max_length - 3].rstrip()}..."

    def _feedback_request(self, candidates: Sequence[_NormalizedCandidate]) -> str:
        if not candidates:
            return (
                "Feedback requested: no reusable memory candidate was available. "
                "Please confirm whether the controller should continue without memory or retry retrieval."
            )
        top_candidate = candidates[0]
        return (
            "Feedback requested: retrieval evidence is ambiguous. "
            f"Should memory {top_candidate.candidate_id} be reused, or should the controller abstain?"
        )

    def _high_recall_safety_notes(
        self,
        context: RLContext,
        candidates: Sequence[_NormalizedCandidate],
    ) -> tuple[str, ...]:
        notes = [
            "high-recall retrieval may include partial matches; verify the fix before reuse",
        ]
        if float(context.score_margin) < self.precision_margin_threshold:
            notes.append("top candidates are close in score, which increases ambiguity")
        if len(candidates) > self.high_recall_limit:
            notes.append("only the highest-ranked candidates were included in the summary")
        return tuple(notes)

    def _make_output(
        self,
        action_key: str,
        *,
        behavior_action: str,
        payload: str = "",
        injected_ids: tuple[str, ...] = (),
        should_inject_memory: bool = False,
        should_abstain: bool = False,
        should_ask_feedback: bool = False,
        safety_notes: tuple[str, ...] = (),
        metadata: dict[str, object] | None = None,
    ) -> MemoryActionOutput:
        behavior_metadata = get_action_metadata(behavior_action)
        merged_metadata: dict[str, object] = {
            "behavior_action": behavior_action,
            "selected_action": action_key,
            "safety_notes": list(safety_notes),
        }
        if metadata:
            merged_metadata.update(metadata)
        return MemoryActionOutput(
            action_key=action_key,
            injected_text=payload,
            selected_candidate_ids=injected_ids,
            token_cost=_safe_float(behavior_metadata.get("expected_token_cost")),
            latency_ms=_safe_float(behavior_metadata.get("expected_latency_cost")),
            metadata=merged_metadata,
            should_inject_memory=should_inject_memory,
            should_abstain=should_abstain,
            should_ask_feedback=should_ask_feedback,
            safety_notes=safety_notes,
        )

    @staticmethod
    def _normalize_feedback_type(
        action_key: str,
        feedback_type: str,
        *,
        is_correct_abstain: bool,
    ) -> str:
        if is_correct_abstain:
            return "correct_abstain"
        if action_key == "abstain" and feedback_type in {"candidate_accepted", "fix_verified"}:
            return "wrong_abstain"
        if feedback_type not in FEEDBACK_TYPES:
            allowed = ", ".join(FEEDBACK_TYPES)
            raise ValueError(f"Invalid feedback_type {feedback_type!r}; expected one of: {allowed}")
        return feedback_type

    @staticmethod
    def _build_metrics(
        output: MemoryActionOutput,
        reward_components: RewardComponents | None,
        total_reward: float,
    ) -> PolicyMetrics:
        return PolicyMetrics(
            episode_count=1,
            decision_count=1,
            accepted_count=1 if reward_components and reward_components.accepted_reward > 0.0 else 0,
            verified_fix_count=1 if reward_components and reward_components.verified_fix_reward > 0.0 else 0,
            false_positive_count=1 if reward_components and reward_components.false_positive_penalty < 0.0 else 0,
            abstention_count=1 if output.should_abstain else 0,
            total_reward=total_reward,
            mean_reward=total_reward,
        )


__all__ = ["RiskSensitiveMemoryController"]
