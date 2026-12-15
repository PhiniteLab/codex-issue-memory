"""Deterministic offline feedback replay for memory-control policies.

Replay reads logged events, reconstructs ``RLContext`` from ``context_features``,
validates the available action set, asks a policy to select an action, computes a
reward from the logged ``feedback_type``, updates the policy, and records one
episode result.  This is logged-feedback replay only: it is useful for
reproducible policy comparisons, but it is not a true counterfactual guarantee
for actions that differ from the originally logged action.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from .actions import available_default_actions, validate_action
from .context import RLContextBuilder
from .off_policy_eval import OFFLINE_LIMITATION_NOTE, evaluate_policy_results
from .policies import MemoryPolicy
from .rewards import FEEDBACK_TYPES, compute_reward
from .types import PolicyDecision, ReplayEvent, RewardComponents, RewardConfig, RLContext

ReplayRecord = Mapping[str, Any] | ReplayEvent
ReplayResult = dict[str, Any]


class ReplayResultsPath(dict[str, str]):
    """Subscriptable write-result object with common ``Path`` conveniences."""

    def __init__(self, replay_results: Path) -> None:
        super().__init__({"replay_results": str(replay_results)})
        self._path = replay_results

    def exists(self) -> bool:
        return self._path.exists()

    def read_text(self, encoding: str | None = None) -> str:
        return self._path.read_text(encoding=encoding)

    def __fspath__(self) -> str:
        return str(self._path)


def _safe_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float, str)):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _safe_str(value: object, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _event_to_mapping(event: ReplayRecord) -> Mapping[str, Any]:
    if isinstance(event, ReplayEvent):
        return _replay_event_to_dict(event)
    return event


def _replay_event_to_dict(event: ReplayEvent) -> dict[str, Any]:
    payload = asdict(event)
    context = event.context.to_dict() if event.context is not None else None
    payload["context"] = context
    payload["context_features"] = context
    payload["candidate_scores"] = list(event.candidate_scores)
    return payload


def _normalize_json_event(raw_event: Mapping[str, Any], index: int) -> dict[str, Any]:
    context_features = raw_event.get("context_features")
    if context_features is None:
        context_features = raw_event.get("context")
    context = RLContext.from_dict(context_features if isinstance(context_features, Mapping) else {})

    candidate_scores = raw_event.get("candidate_scores")
    if not isinstance(candidate_scores, Sequence) or isinstance(candidate_scores, (str, bytes)):
        if context.candidate_count > 0.0:
            candidate_scores = [context.top1_score, context.top2_score]
        else:
            candidate_scores = []

    available_actions = raw_event.get("available_actions")
    if not isinstance(available_actions, Sequence) or isinstance(available_actions, (str, bytes)):
        available_actions = available_default_actions()
    validated_actions: list[str] = []
    for action in available_actions:
        action_key = str(action)
        validate_action(action_key)
        if action_key not in validated_actions:
            validated_actions.append(action_key)
    if not validated_actions:
        raise ValueError("available_actions must contain at least one valid action")

    feedback_type = _safe_str(raw_event.get("feedback_type"), "implicit_ignore")
    if feedback_type not in FEEDBACK_TYPES:
        allowed = ", ".join(FEEDBACK_TYPES)
        raise ValueError(f"Invalid feedback_type {feedback_type!r}; expected one of: {allowed}")

    event_id = _safe_str(raw_event.get("event_id"), f"event_{index:05d}")
    return {
        "event_id": event_id,
        "context": context,
        "candidate_scores": list(candidate_scores),
        "available_actions": validated_actions,
        "feedback_type": feedback_type,
        "latency_ms": _safe_float(raw_event.get("latency_ms", context.estimated_latency_ms)),
        "token_cost": _safe_float(raw_event.get("token_cost", context.estimated_token_cost)),
        "logged_action": _safe_str(raw_event.get("logged_action", raw_event.get("action_key", ""))),
        "expected_decision": _safe_str(raw_event.get("expected_decision", "")),
        "gold_memory_id": raw_event.get("gold_memory_id", raw_event.get("candidate_memory_id")),
        "metadata": dict(raw_event),
    }


def _load_json_lines(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        payload = json.loads(stripped)
        if not isinstance(payload, dict):
            raise ValueError(f"Replay JSONL line {line_number} must be an object")
        records.append(payload)
    return records


def load_replay_events(path: str | Path) -> list[dict[str, Any]]:
    """Load replay events from JSONL or JSON and normalize core replay fields.

    The loader preserves each raw event under ``metadata`` while normalizing
    ``context_features`` into ``RLContext`` and validating ``available_actions``.
    """
    replay_path = Path(path)
    if replay_path.suffix == ".jsonl":
        raw_records = _load_json_lines(replay_path)
    else:
        payload = json.loads(replay_path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            raw_records = [item for item in payload if isinstance(item, dict)]
            if len(raw_records) != len(payload):
                raise ValueError("Replay JSON array must contain only objects")
        elif isinstance(payload, dict):
            events = payload.get("events", [])
            if not isinstance(events, list):
                raise ValueError("Replay JSON object must contain an events array")
            raw_records = [item for item in events if isinstance(item, dict)]
            if len(raw_records) != len(events):
                raise ValueError("Replay events array must contain only objects")
        else:
            raise ValueError("Replay file must contain JSON object, array, or JSONL objects")
    return [_normalize_json_event(record, index) for index, record in enumerate(raw_records)]


def _context_from_event(event: ReplayRecord) -> RLContext:
    mapping = _event_to_mapping(event)
    context = mapping.get("context")
    if isinstance(context, RLContext):
        return context
    context_features = mapping.get("context_features", context)
    if isinstance(context_features, Mapping):
        return RLContext.from_dict(context_features)
    if isinstance(event, ReplayEvent):
        return RLContextBuilder.from_replay_event(event)
    return RLContextBuilder.safe_default_empty_context()


def _available_actions_from_event(event: ReplayRecord) -> list[str]:
    mapping = _event_to_mapping(event)
    raw_actions = mapping.get("available_actions", available_default_actions())
    if not isinstance(raw_actions, Sequence) or isinstance(raw_actions, (str, bytes)):
        raw_actions = available_default_actions()
    validated: list[str] = []
    for raw_action in raw_actions:
        action_key = str(raw_action)
        validate_action(action_key)
        if action_key not in validated:
            validated.append(action_key)
    if not validated:
        raise ValueError("available_actions must contain at least one valid action")
    return validated


def _event_metadata(event: ReplayRecord) -> dict[str, Any]:
    mapping = _event_to_mapping(event)
    metadata = mapping.get("metadata")
    if isinstance(metadata, Mapping):
        return dict(metadata)
    return dict(mapping)


def _select_action(policy: MemoryPolicy, context: RLContext, available_actions: list[str], metadata: Mapping[str, Any]) -> PolicyDecision:
    select_with_metadata = getattr(policy, "select_action_with_metadata", None)
    if callable(select_with_metadata):
        decision = select_with_metadata(context, available_actions, dict(metadata))
    else:
        decision = policy.select_action(context, available_actions)
    if not isinstance(decision, PolicyDecision):
        raise TypeError("policy select_action must return PolicyDecision")
    return decision


def _reward_to_dict(reward: RewardComponents) -> dict[str, float]:
    return {
        "verified_fix_reward": float(reward.verified_fix_reward),
        "accepted_reward": float(reward.accepted_reward),
        "correct_abstain_reward": float(reward.correct_abstain_reward),
        "false_positive_penalty": float(reward.false_positive_penalty),
        "rejected_penalty": float(reward.rejected_penalty),
        "latency_penalty": float(reward.latency_penalty),
        "token_penalty": float(reward.token_penalty),
        "total_reward": float(reward.total_reward),
    }


def _json_default(value: object) -> object:
    if isinstance(value, RLContext):
        return value.to_dict()
    if is_dataclass(value):
        return asdict(value)  # type: ignore[arg-type]
    if isinstance(value, Path):
        return str(value)
    return str(value)


def replay_policy(
    policy: MemoryPolicy,
    events: Sequence[ReplayRecord],
    reward_config: RewardConfig,
    seed: int = 0,
) -> ReplayResult:
    """Replay one policy over logged events and return episodes plus metrics.

    Rewards are computed from each event's observed ``feedback_type`` and then
    used to update the selected policy.  Because unobserved action outcomes are
    unavailable, this is deterministic logged-feedback replay rather than an
    unbiased counterfactual off-policy evaluation.
    """
    if hasattr(policy, "reset"):
        policy.reset(seed)

    episodes: list[dict[str, Any]] = []
    policy_name = str(getattr(policy, "policy_name", policy.__class__.__name__))
    for index, event in enumerate(events):
        mapping = _event_to_mapping(event)
        context = _context_from_event(event)
        available_actions = _available_actions_from_event(event)
        metadata = _event_metadata(event)
        decision = _select_action(policy, context, available_actions, metadata)
        validate_action(decision.action_key)
        if decision.action_key not in available_actions:
            raise ValueError(
                f"Policy {policy_name!r} selected unavailable action {decision.action_key!r} for event {index}"
            )

        feedback_type = _safe_str(mapping.get("feedback_type"), "implicit_ignore")
        if feedback_type not in FEEDBACK_TYPES:
            allowed = ", ".join(FEEDBACK_TYPES)
            raise ValueError(f"Invalid feedback_type {feedback_type!r}; expected one of: {allowed}")
        latency_ms = _safe_float(mapping.get("latency_ms", context.estimated_latency_ms))
        token_cost = _safe_float(mapping.get("token_cost", context.estimated_token_cost))
        reward = compute_reward(
            feedback_type,
            latency_cost=latency_ms,
            token_cost=token_cost,
            config=reward_config,
        )
        policy.update(decision, reward)

        episode = {
            "episode_id": _safe_str(mapping.get("event_id"), f"event_{index:05d}"),
            "event_id": _safe_str(mapping.get("event_id"), f"event_{index:05d}"),
            "policy_name": policy_name,
            "seed": int(seed),
            "selected_action": decision.selected_action,
            "logged_action": _safe_str(mapping.get("logged_action", mapping.get("action_key", ""))),
            "available_actions": list(available_actions),
            "feedback_type": feedback_type,
            "latency_ms": latency_ms,
            "token_cost": token_cost,
            "reward": _reward_to_dict(reward),
            "total_reward": float(reward.total_reward),
            "decision_score": float(decision.selected_score),
            "decision_reason": decision.reason,
            "decision_metadata": dict(decision.metadata),
            "is_verified_fix": feedback_type == "fix_verified",
            "is_false_positive": feedback_type == "false_positive",
            "offline_limitation": OFFLINE_LIMITATION_NOTE,
        }
        episodes.append(episode)

    metrics = evaluate_policy_results(episodes)
    return {
        "policy_name": policy_name,
        "seed": int(seed),
        "episode_count": len(episodes),
        "episodes": episodes,
        "metrics": metrics,
        "policy_state": policy.to_dict(),
        "offline_limitation": OFFLINE_LIMITATION_NOTE,
    }


def replay_multiple_policies(
    policies: Mapping[str, MemoryPolicy] | Sequence[MemoryPolicy],
    events: Sequence[ReplayRecord],
    reward_config: RewardConfig,
    seeds: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Replay multiple named policies for one or more deterministic seeds."""
    replay_seeds = list(seeds) if seeds is not None else [0]
    policy_results: dict[str, list[ReplayResult]] = {}
    if isinstance(policies, Mapping):
        policy_items = [(str(policy_label), policy) for policy_label, policy in policies.items()]
    else:
        policy_items = [
            (str(getattr(policy, "policy_name", policy.__class__.__name__)), policy)
            for policy in policies
        ]
    for policy_label, policy in policy_items:
        setattr(policy, "policy_name", policy_label)
        policy_results[str(policy_label)] = []
        for seed in replay_seeds:
            policy_results[str(policy_label)].append(replay_policy(policy, events, reward_config, int(seed)))
    return {
        "seeds": replay_seeds,
        "results": policy_results,
        "offline_limitation": OFFLINE_LIMITATION_NOTE,
    }


def write_replay_results(results: Mapping[str, Any], output_dir: str | Path) -> ReplayResultsPath:
    """Write replay results as deterministic JSON under ``output_dir``."""
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    index_path = target_dir / "replay_results.json"
    index_path.write_text(
        json.dumps(results, indent=2, sort_keys=True, default=_json_default) + "\n",
        encoding="utf-8",
    )
    return ReplayResultsPath(index_path)


__all__ = [
    "ReplayRecord",
    "ReplayResult",
    "ReplayResultsPath",
    "load_replay_events",
    "replay_policy",
    "replay_multiple_policies",
    "write_replay_results",
]
