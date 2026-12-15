from __future__ import annotations

import pytest

from codex_issue_memory.rl import (
    available_default_actions,
    get_action_metadata,
    validate_action,
)


EXPECTED_ACTIONS = [
    "no_memory",
    "top1_resolution",
    "top3_summary",
    "high_precision_retrieval",
    "high_recall_retrieval",
    "abstain",
    "ask_feedback",
]


def test_action_set_exact() -> None:
    assert available_default_actions() == EXPECTED_ACTIONS


def test_metadata_contains_required_fields_for_each_action() -> None:
    required = {
        "action_key",
        "description",
        "expected_token_cost",
        "expected_latency_cost",
        "is_memory_injection",
        "is_abstention",
        "is_feedback_request",
        "risk_level",
    }
    for action_key in EXPECTED_ACTIONS:
        metadata = get_action_metadata(action_key)
        assert set(metadata) == required
        assert metadata["action_key"] == action_key


def test_invalid_action_raises_value_error() -> None:
    with pytest.raises(ValueError):
        validate_action("inject_everything")
