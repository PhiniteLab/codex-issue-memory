"""Deterministic adapters between retrieval outputs and RL controller inputs."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from math import ceil, exp, log
from typing import Any, TypedDict

from .types import RLContext

_DEFAULT_ACTION_TRAILER: tuple[str, ...] = ("no_memory", "abstain", "ask_feedback")
_SCORE_KEYS: tuple[str, ...] = (
    "score",
    "final_score",
    "retrieval_score",
    "decision_confidence",
    "confidence",
    "strategy_bandit_final_score",
    "base_score",
)
_ID_KEYS: tuple[str, ...] = (
    "memory_id",
    "candidate_id",
    "retrieval_candidate_id",
    "variant_id",
    "id",
    "pattern_id",
)
_TEXT_KEYS: tuple[str, ...] = (
    "textual_resolution",
    "resolution",
    "canonical_fix",
    "summary",
    "text",
    "verification_steps",
    "title",
)
_FAMILY_KEYS: tuple[str, ...] = ("failure_family", "error_family")
_ENTITY_KEYS: tuple[str, ...] = (
    "entity_match_ratio",
    "entity_match_score",
)
_GOLD_KEYS: tuple[str, ...] = (
    "gold_compatibility",
    "gold_match_score",
    "matched_gold_compatibility",
)
_GOLD_BOOLEAN_KEYS: tuple[str, ...] = ("is_gold_match", "matches_gold")
_COMMAND_MATCH_KEYS: tuple[str, ...] = ("command_signature_match", "command_score")
_PATH_MATCH_KEYS: tuple[str, ...] = ("path_signature_match", "path_score")
_STACK_MATCH_KEYS: tuple[str, ...] = ("stack_signature_match", "stack_match_score")


class NormalizedCandidateDict(TypedDict):
    candidate_id: str
    textual_resolution: str
    score: float
    failure_family: str
    entity_match_ratio: float
    gold_compatibility: float
    raw_candidate: object


class ActionPayloads(TypedDict):
    no_memory: str
    top1_resolution: str
    top3_summary: str
    high_precision_retrieval: str
    high_recall_retrieval: str
    abstain: str
    ask_feedback: str


class ActionPayloadBundle(TypedDict):
    candidate_count: int
    candidate_ids: list[str]
    candidates: list[NormalizedCandidateDict]
    available_actions: list[str]
    context_features: dict[str, float]
    estimated_token_cost: float
    estimated_latency_ms: float
    action_payloads: ActionPayloads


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


def _clamp_unit_interval(value: float) -> float:
    return min(max(float(value), 0.0), 1.0)


def _as_mapping(value: object) -> Mapping[str, object] | None:
    return value if isinstance(value, Mapping) else None


def _candidate_sources(candidate: object) -> list[Mapping[str, object]]:
    sources: list[Mapping[str, object]] = []
    direct = _as_mapping(candidate)
    if direct is not None:
        sources.append(direct)

    for attr in ("candidate", "best_variant", "features", "retrieval_signals", "metadata"):
        nested = _as_mapping(getattr(candidate, attr, None))
        if nested is not None:
            sources.append(nested)

    expanded: list[Mapping[str, object]] = []
    for source in sources:
        expanded.append(source)
        for key in ("candidate", "best_variant", "features", "retrieval_signals", "metadata"):
            nested = _as_mapping(source.get(key))
            if nested is not None:
                expanded.append(nested)
    return expanded


def _extract_value(candidate: object, keys: Sequence[str]) -> object | None:
    for key in keys:
        value = getattr(candidate, key, None)
        if value is not None:
            return value
    for source in _candidate_sources(candidate):
        for key in keys:
            if key in source and source[key] is not None:
                return source[key]
    return None


def _has_explicit_score(candidate: object) -> bool:
    for key in _SCORE_KEYS:
        if getattr(candidate, key, None) is not None:
            return True
    return any(key in source and source[key] is not None for source in _candidate_sources(candidate) for key in _SCORE_KEYS)


def _compact_text(text: str, *, max_length: int = 200) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_length:
        return collapsed
    return f"{collapsed[: max_length - 3].rstrip()}..."


def _normalized_text(candidate: object, *, fallback_index: int) -> str:
    text = safe_extract_textual_resolution(candidate)
    return text or f"Candidate {fallback_index} has no textual resolution."


def _normalize_candidates(candidates: Sequence[object] | None) -> list[NormalizedCandidateDict]:
    normalized: list[NormalizedCandidateDict] = []
    for index, candidate in enumerate(candidates or ()):  # pragma: no branch - small deterministic loop
        normalized.append(
            {
                "candidate_id": safe_extract_candidate_id(candidate, fallback_index=index),
                "textual_resolution": _normalized_text(candidate, fallback_index=index),
                "score": safe_extract_candidate_score(candidate),
                "failure_family": safe_extract_failure_family(candidate),
                "entity_match_ratio": safe_extract_entity_match_ratio(candidate),
                "gold_compatibility": safe_extract_gold_compatibility(candidate),
                "raw_candidate": candidate,
            }
        )
    return sorted(
        normalized,
        key=lambda item: (-item["score"], item["candidate_id"]),
    )


def _score_list(
    candidates: Sequence[object] | None = None,
    *,
    scores: Sequence[float] | None = None,
) -> list[float]:
    if scores is not None:
        return sorted((_safe_float(score) for score in scores), reverse=True)
    return sorted((safe_extract_candidate_score(candidate) for candidate in candidates or ()), reverse=True)


def _context_value(context: RLContext | Mapping[str, object] | None, key: str) -> object | None:
    if context is None:
        return None
    if isinstance(context, Mapping):
        return context.get(key)
    return getattr(context, key, None)


def _estimate_family_confidence(
    normalized_candidates: Sequence[NormalizedCandidateDict],
    *,
    query_profile: object | None,
) -> float:
    families = [str(item["failure_family"]).strip() for item in normalized_candidates if str(item["failure_family"]).strip()]
    if not families:
        return 0.0
    query_family = str(getattr(query_profile, "error_family", "") or "").strip()
    if query_family:
        matches = sum(1 for family in families if family == query_family)
        return float(matches) / float(len(families))
    counts = Counter(families)
    return float(max(counts.values())) / float(len(families))


def _estimate_signature_match(
    candidates: Sequence[object] | None,
    keys: Sequence[str],
) -> float:
    if not candidates:
        return 0.0
    values = [_safe_float(_extract_value(candidate, keys), 0.0) for candidate in candidates]
    if not values:
        return 0.0
    return _clamp_unit_interval(max(values))


def _estimate_stack_match(
    candidates: Sequence[object] | None,
    *,
    query_profile: object | None,
) -> float:
    direct = _estimate_signature_match(candidates, _STACK_MATCH_KEYS)
    if direct > 0.0:
        return direct
    query_stack = str(getattr(query_profile, "stack_signature", "") or "").strip()
    if not query_stack:
        return 0.0
    for candidate in candidates or ():
        variant = _extract_value(candidate, ("best_variant",))
        if isinstance(variant, Mapping):
            if str(variant.get("stack_signature", "") or "").strip() == query_stack:
                return 1.0
    return 0.0


def _feedback_request(candidate_id: str | None) -> str:
    if not candidate_id:
        return (
            "Feedback requested: no reusable memory candidate was available. "
            "Please confirm whether the controller should continue without memory or retry retrieval."
        )
    return (
        "Feedback requested: retrieval evidence is ambiguous. "
        f"Should memory {candidate_id} be reused, or should the controller abstain?"
    )


def _summarize_candidates(
    normalized_candidates: Sequence[NormalizedCandidateDict],
    *,
    header: str,
) -> str:
    if not normalized_candidates:
        return ""
    lines = [f"{header}:"]
    for item in normalized_candidates:
        lines.append(
            f"- {item['candidate_id']} (score={item['score']:.3f}): {_compact_text(item['textual_resolution'])}"
        )
    return "\n".join(lines)


def safe_extract_candidate_id(candidate: object, fallback_index: int = 0) -> str:
    """Return a deterministic candidate identifier across dict/object retrieval formats."""
    value = _extract_value(candidate, _ID_KEYS)
    if value is None:
        return f"candidate_{fallback_index}"
    text = str(value).strip()
    return text or f"candidate_{fallback_index}"


def safe_extract_candidate_score(candidate: object) -> float:
    """Return the best available candidate score or ``0.0`` when no score exists."""
    return _safe_float(_extract_value(candidate, _SCORE_KEYS), 0.0)


def safe_extract_textual_resolution(candidate: object) -> str:
    """Return the best textual fix/resolution string or ``""`` when unavailable."""
    best_variant = _extract_value(candidate, ("best_variant",))
    if isinstance(best_variant, Mapping):
        for key in _TEXT_KEYS:
            value = best_variant.get(key)
            if value is not None:
                text = str(value).strip()
                if text:
                    return text
    value = _extract_value(candidate, _TEXT_KEYS)
    if value is None:
        return ""
    return str(value).strip()


def safe_extract_failure_family(candidate: object) -> str:
    """Return the best available failure family label or ``""`` when unavailable."""
    value = _extract_value(candidate, _FAMILY_KEYS)
    if value is None:
        return ""
    return str(value).strip()


def safe_extract_entity_match_ratio(candidate: object) -> float:
    """Return a clamped entity-match ratio with ``0.0`` as the safe default."""
    return _clamp_unit_interval(_safe_float(_extract_value(candidate, _ENTITY_KEYS), 0.0))


def safe_extract_gold_compatibility(candidate: object) -> float:
    """Return a clamped gold-compatibility proxy with ``0.0`` as the safe default."""
    for key in _GOLD_BOOLEAN_KEYS:
        value = _extract_value(candidate, (key,))
        if value is not None:
            return 1.0 if bool(value) else 0.0
    return _clamp_unit_interval(_safe_float(_extract_value(candidate, _GOLD_KEYS), 0.0))


def compute_score_margin(
    candidates: Sequence[object] | None = None,
    *,
    scores: Sequence[float] | None = None,
) -> float:
    """Return ``top1 - top2`` or ``top1`` when only one score is available."""
    ordered_scores = _score_list(candidates, scores=scores)
    if not ordered_scores:
        return 0.0
    if len(ordered_scores) == 1:
        return float(ordered_scores[0])
    return float(ordered_scores[0] - ordered_scores[1])


def estimate_candidate_entropy(
    candidates: Sequence[object] | None = None,
    *,
    scores: Sequence[float] | None = None,
) -> float:
    """Return normalized softmax entropy over candidate scores, or ``0.0`` when absent."""
    ordered_scores = _score_list(candidates, scores=scores)
    if len(ordered_scores) <= 1:
        return 0.0
    maximum = max(ordered_scores)
    weights = [exp(score - maximum) for score in ordered_scores]
    total = sum(weights)
    if total <= 0.0:
        return 0.0
    entropy = 0.0
    for weight in weights:
        probability = weight / total
        entropy -= probability * log(probability)
    return float(entropy / log(float(len(weights))))


def estimate_token_cost(
    textual_resolution: str | None = None,
    *,
    candidates: Sequence[object] | None = None,
    limit: int | None = None,
) -> float:
    """Approximate token cost from text length using a deterministic 4-char/token proxy."""
    text = (textual_resolution or "").strip()
    if not text and candidates:
        normalized = _normalize_candidates(candidates)
        if limit is not None:
            normalized = normalized[: max(limit, 0)]
        text = "\n".join(str(item["textual_resolution"]) for item in normalized).strip()
    if not text:
        return 0.0
    compact = " ".join(text.split())
    return float(max(1, ceil(len(compact) / 4.0)))


def estimate_latency_cost(
    candidate_count: int | Sequence[object] | None,
    *,
    action_key: str = "top1_resolution",
) -> float:
    """Return a deterministic latency proxy from candidate count and action complexity."""
    if isinstance(candidate_count, Sequence) and not isinstance(candidate_count, (str, bytes, bytearray)):
        count = len(candidate_count)
    else:
        count = _safe_int(candidate_count, 0)
    if count <= 0:
        return 0.0
    multipliers = {
        "no_memory": 0.2,
        "abstain": 0.25,
        "ask_feedback": 0.4,
        "top1_resolution": 1.0,
        "top3_summary": 1.35,
        "high_precision_retrieval": 1.15,
        "high_recall_retrieval": 1.6,
    }
    base_latency = 4.0 + (3.0 * float(count))
    return float(round(base_latency * multipliers.get(action_key, 1.0), 6))


def build_available_actions(
    candidates: Sequence[object] | None,
    *,
    context: RLContext | Mapping[str, object] | None = None,
    top1_score: float | None = None,
    score_margin: float | None = None,
) -> list[str]:
    """Return the action subset available for the supplied retrieval evidence."""
    candidate_count = len(candidates or ())
    if candidate_count <= 0:
        return list(_DEFAULT_ACTION_TRAILER)

    confidence_signal = (
        top1_score is not None
        or score_margin is not None
        or _context_value(context, "top1_score") is not None
        or _context_value(context, "score_margin") is not None
        or any(_has_explicit_score(candidate) for candidate in candidates or ())
    )

    actions = ["top1_resolution"]
    if candidate_count >= 3:
        actions.append("top3_summary")
    if confidence_signal:
        actions.append("high_precision_retrieval")
    if candidate_count > 1:
        actions.append("high_recall_retrieval")
    actions.extend(_DEFAULT_ACTION_TRAILER)
    return actions


def candidates_to_context(
    candidates: Sequence[object] | None,
    *,
    decision: object | None = None,
    query_profile: object | None = None,
    family_confidence: float | None = None,
    entity_match_ratio: float | None = None,
    command_signature_match: float | None = None,
    path_signature_match: float | None = None,
    stack_signature_match: float | None = None,
    session_rejection_count: float = 0.0,
    historical_acceptance_rate: float = 0.0,
    historical_false_positive_rate: float = 0.0,
    token_budget_remaining: float = 0.0,
) -> RLContext:
    """Build an ``RLContext`` from permissive retrieval candidates and optional decision/query hints."""
    normalized = _normalize_candidates(candidates)
    if not normalized:
        return RLContext.from_dict({})

    candidate_scores = [item["score"] for item in normalized]
    top1_score = _safe_float(getattr(decision, "top_score", None), candidate_scores[0])
    top2_default = candidate_scores[1] if len(candidate_scores) > 1 else 0.0
    top2_score = _safe_float(getattr(decision, "second_score", None), top2_default)
    score_margin = _safe_float(getattr(decision, "gap", None), compute_score_margin(scores=candidate_scores))
    family_value = (
        _safe_float(family_confidence)
        if family_confidence is not None
        else _safe_float(getattr(decision, "confidence", None), _estimate_family_confidence(normalized, query_profile=query_profile))
    )
    entity_value = (
        _clamp_unit_interval(_safe_float(entity_match_ratio))
        if entity_match_ratio is not None
        else max(_clamp_unit_interval(_safe_float(item["entity_match_ratio"])) for item in normalized)
    )
    command_value = (
        _clamp_unit_interval(_safe_float(command_signature_match))
        if command_signature_match is not None
        else _estimate_signature_match(candidates, _COMMAND_MATCH_KEYS)
    )
    path_value = (
        _clamp_unit_interval(_safe_float(path_signature_match))
        if path_signature_match is not None
        else _estimate_signature_match(candidates, _PATH_MATCH_KEYS)
    )
    stack_value = (
        _clamp_unit_interval(_safe_float(stack_signature_match))
        if stack_signature_match is not None
        else _estimate_stack_match(candidates, query_profile=query_profile)
    )
    estimated_token_cost = estimate_token_cost(candidates=normalized, limit=min(len(normalized), 3))
    estimated_latency_ms = estimate_latency_cost(len(normalized), action_key="top1_resolution")

    return RLContext(
        top1_score=top1_score,
        top2_score=top2_score,
        score_margin=score_margin,
        candidate_entropy=estimate_candidate_entropy(scores=candidate_scores),
        candidate_count=float(len(normalized)),
        family_confidence=family_value,
        entity_match_ratio=entity_value,
        command_signature_match=command_value,
        path_signature_match=path_value,
        stack_signature_match=stack_value,
        session_rejection_count=float(session_rejection_count),
        historical_acceptance_rate=float(historical_acceptance_rate),
        historical_false_positive_rate=float(historical_false_positive_rate),
        estimated_latency_ms=estimated_latency_ms,
        estimated_token_cost=estimated_token_cost,
        token_budget_remaining=float(token_budget_remaining),
    )


def candidates_to_action_payload(
    candidates: Sequence[object] | None,
    *,
    decision: object | None = None,
    query_profile: object | None = None,
    top3_limit: int = 3,
    high_recall_limit: int = 5,
    token_budget_remaining: float = 0.0,
) -> ActionPayloadBundle:
    """Normalize candidates into controller-ready action payloads and metadata."""
    normalized = _normalize_candidates(candidates)
    context = candidates_to_context(
        normalized,
        decision=decision,
        query_profile=query_profile,
        token_budget_remaining=token_budget_remaining,
    )
    available_actions = build_available_actions(normalized, context=context)
    top_candidate = normalized[0] if normalized else None
    top1_text = str(top_candidate["textual_resolution"]) if top_candidate is not None else ""
    top1_id = str(top_candidate["candidate_id"]) if top_candidate is not None else ""
    top3_summary = _summarize_candidates(
        normalized[: max(top3_limit, 0)],
        header="Top candidate resolutions",
    )
    high_recall_summary = _summarize_candidates(
        normalized[: max(high_recall_limit, 0)],
        header="Broad memory evidence",
    )
    action_payloads: ActionPayloads = {
        "no_memory": "",
        "top1_resolution": top1_text,
        "top3_summary": top3_summary,
        "high_precision_retrieval": top1_text,
        "high_recall_retrieval": high_recall_summary,
        "abstain": "",
        "ask_feedback": _feedback_request(top1_id or None),
    }
    return {
        "candidate_count": len(normalized),
        "candidate_ids": [str(item["candidate_id"]) for item in normalized],
        "candidates": normalized,
        "available_actions": available_actions,
        "context_features": context.to_dict(),
        "estimated_token_cost": estimate_token_cost(candidates=normalized, limit=min(len(normalized), 3)),
        "estimated_latency_ms": estimate_latency_cost(len(normalized), action_key="top1_resolution"),
        "action_payloads": action_payloads,
    }


__all__ = [
    "build_available_actions",
    "candidates_to_action_payload",
    "candidates_to_context",
    "compute_score_margin",
    "estimate_candidate_entropy",
    "estimate_latency_cost",
    "estimate_token_cost",
    "safe_extract_candidate_id",
    "safe_extract_candidate_score",
    "safe_extract_entity_match_ratio",
    "safe_extract_failure_family",
    "safe_extract_gold_compatibility",
    "safe_extract_textual_resolution",
    "NormalizedCandidateDict",
    "ActionPayloads",
    "ActionPayloadBundle",
]
