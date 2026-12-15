"""Allowed RSCB-MC memory-control actions and deterministic metadata."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

_ALLOWED_ACTIONS: tuple[str, ...] = (
    "no_memory",
    "top1_resolution",
    "top3_summary",
    "high_precision_retrieval",
    "high_recall_retrieval",
    "abstain",
    "ask_feedback",
)

_ACTION_METADATA: dict[str, dict[str, object]] = {
    "no_memory": {
        "action_key": "no_memory",
        "description": "Do not inject memory into the current response.",
        "expected_token_cost": 0.0,
        "expected_latency_cost": 0.0,
        "is_memory_injection": False,
        "is_abstention": False,
        "is_feedback_request": False,
        "risk_level": "low",
    },
    "top1_resolution": {
        "action_key": "top1_resolution",
        "description": "Inject the single highest-scoring verified resolution.",
        "expected_token_cost": 180.0,
        "expected_latency_cost": 20.0,
        "is_memory_injection": True,
        "is_abstention": False,
        "is_feedback_request": False,
        "risk_level": "medium",
    },
    "top3_summary": {
        "action_key": "top3_summary",
        "description": "Summarize the top three candidate memories for cautious reuse.",
        "expected_token_cost": 360.0,
        "expected_latency_cost": 35.0,
        "is_memory_injection": True,
        "is_abstention": False,
        "is_feedback_request": False,
        "risk_level": "medium",
    },
    "high_precision_retrieval": {
        "action_key": "high_precision_retrieval",
        "description": "Use only high-confidence, high-specificity memory evidence.",
        "expected_token_cost": 220.0,
        "expected_latency_cost": 45.0,
        "is_memory_injection": True,
        "is_abstention": False,
        "is_feedback_request": False,
        "risk_level": "low",
    },
    "high_recall_retrieval": {
        "action_key": "high_recall_retrieval",
        "description": "Retrieve broader memory evidence when missing a fix is costly.",
        "expected_token_cost": 520.0,
        "expected_latency_cost": 70.0,
        "is_memory_injection": True,
        "is_abstention": False,
        "is_feedback_request": False,
        "risk_level": "high",
    },
    "abstain": {
        "action_key": "abstain",
        "description": "Explicitly abstain from memory reuse because evidence is unsafe.",
        "expected_token_cost": 20.0,
        "expected_latency_cost": 5.0,
        "is_memory_injection": False,
        "is_abstention": True,
        "is_feedback_request": False,
        "risk_level": "low",
    },
    "ask_feedback": {
        "action_key": "ask_feedback",
        "description": "Ask for feedback to disambiguate uncertain memory applicability.",
        "expected_token_cost": 60.0,
        "expected_latency_cost": 10.0,
        "is_memory_injection": False,
        "is_abstention": False,
        "is_feedback_request": True,
        "risk_level": "low",
    },
}


def validate_action(action_key: str) -> None:
    """Raise ValueError when an action is outside the exact allowed action set."""
    if action_key not in _ACTION_METADATA:
        allowed = ", ".join(_ALLOWED_ACTIONS)
        raise ValueError(f"Invalid RL action {action_key!r}; expected one of: {allowed}")


def get_action_metadata(action_key: str) -> dict[str, Any]:
    """Return a defensive copy of metadata for an allowed action."""
    validate_action(action_key)
    return deepcopy(_ACTION_METADATA[action_key])


def available_default_actions() -> list[str]:
    """Return the exact default action list in policy iteration order."""
    return list(_ALLOWED_ACTIONS)


__all__ = [
    "get_action_metadata",
    "validate_action",
    "available_default_actions",
]
