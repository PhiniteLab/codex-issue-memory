"""Deterministic builders for RL memory-control context vectors."""

from __future__ import annotations

from math import log
from typing import Any, Sequence

from .types import RLContext, ReplayEvent


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_scores(candidate_scores: Sequence[Any] | None) -> list[float]:
    if candidate_scores is None:
        return []
    return [_safe_float(score) for score in candidate_scores]


def _candidate_entropy(scores: Sequence[float]) -> float:
    """Return normalized Shannon entropy over non-negative candidate weights."""
    if len(scores) <= 1:
        return 0.0
    non_negative = [max(float(score), 0.0) for score in scores]
    total = sum(non_negative)
    if total <= 0.0:
        return 0.0
    entropy = 0.0
    for score in non_negative:
        if score <= 0.0:
            continue
        probability = score / total
        entropy -= probability * log(probability)
    return entropy / log(float(len(non_negative)))


class RLContextBuilder:
    """Build fixed-order RL contexts from retrieval scores or replay records."""

    @staticmethod
    def from_candidate_scores(
        candidate_scores: Sequence[Any] | None,
        *,
        family_confidence: Any = 0.0,
        entity_match_ratio: Any = 0.0,
        command_signature_match: Any = 0.0,
        path_signature_match: Any = 0.0,
        stack_signature_match: Any = 0.0,
        session_rejection_count: Any = 0.0,
        historical_acceptance_rate: Any = 0.0,
        historical_false_positive_rate: Any = 0.0,
        estimated_latency_ms: Any = 0.0,
        estimated_token_cost: Any = 0.0,
        token_budget_remaining: Any = 0.0,
    ) -> RLContext:
        """Build context from score features and optional deterministic side signals."""
        scores = _safe_scores(candidate_scores)
        sorted_scores = sorted(scores, reverse=True)
        top1_score = sorted_scores[0] if len(sorted_scores) >= 1 else 0.0
        top2_score = sorted_scores[1] if len(sorted_scores) >= 2 else 0.0
        return RLContext(
            top1_score=float(top1_score),
            top2_score=float(top2_score),
            score_margin=float(top1_score - top2_score),
            candidate_entropy=float(_candidate_entropy(sorted_scores)),
            candidate_count=float(len(scores)),
            family_confidence=_safe_float(family_confidence),
            entity_match_ratio=_safe_float(entity_match_ratio),
            command_signature_match=_safe_float(command_signature_match),
            path_signature_match=_safe_float(path_signature_match),
            stack_signature_match=_safe_float(stack_signature_match),
            session_rejection_count=_safe_float(session_rejection_count),
            historical_acceptance_rate=_safe_float(historical_acceptance_rate),
            historical_false_positive_rate=_safe_float(historical_false_positive_rate),
            estimated_latency_ms=_safe_float(estimated_latency_ms),
            estimated_token_cost=_safe_float(estimated_token_cost),
            token_budget_remaining=_safe_float(token_budget_remaining),
        )

    @staticmethod
    def from_replay_event(replay_event: ReplayEvent) -> RLContext:
        """Return the stored context or reconstruct it from replay-event features."""
        if replay_event.context is not None:
            return replay_event.context
        return RLContextBuilder.from_candidate_scores(
            replay_event.candidate_scores,
            family_confidence=replay_event.family_confidence,
            entity_match_ratio=replay_event.entity_match_ratio,
            command_signature_match=replay_event.command_signature_match,
            path_signature_match=replay_event.path_signature_match,
            stack_signature_match=replay_event.stack_signature_match,
            session_rejection_count=replay_event.session_rejection_count,
            historical_acceptance_rate=replay_event.historical_acceptance_rate,
            historical_false_positive_rate=replay_event.historical_false_positive_rate,
            estimated_latency_ms=replay_event.latency_ms,
            estimated_token_cost=replay_event.token_cost,
            token_budget_remaining=replay_event.token_budget_remaining,
        )

    @staticmethod
    def safe_default_empty_context() -> RLContext:
        """Return an all-zero safe context for empty or unavailable retrieval evidence."""
        return RLContext.from_dict({})


__all__ = ["RLContextBuilder"]
