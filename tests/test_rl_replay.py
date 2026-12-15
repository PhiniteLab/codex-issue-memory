from __future__ import annotations

import json
from pathlib import Path

import pytest

from codex_issue_memory.rl.baselines import EpsilonGreedyPolicy, StaticPolicy
from codex_issue_memory.rl.replay import (
    load_replay_events,
    replay_multiple_policies,
    replay_policy,
    write_replay_results,
)
from codex_issue_memory.rl.rewards import default_reward_config


def _events() -> list[dict[str, object]]:
    return [
        {
            "event_id": "e1",
            "context_features": {
                "top1_score": 0.9,
                "top2_score": 0.4,
                "score_margin": 0.5,
                "candidate_entropy": 0.2,
                "candidate_count": 2,
                "estimated_latency_ms": 20,
                "estimated_token_cost": 10,
            },
            "available_actions": ["top1_resolution", "abstain", "no_memory"],
            "feedback_type": "fix_verified",
            "latency_ms": 20,
            "token_cost": 10,
            "logged_action": "top1_resolution",
            "candidate_memory_id": "m1",
        },
        {
            "event_id": "e2",
            "context_features": {
                "top1_score": 0.45,
                "top2_score": 0.43,
                "score_margin": 0.02,
                "candidate_entropy": 0.9,
                "candidate_count": 2,
                "estimated_latency_ms": 15,
                "estimated_token_cost": 8,
            },
            "available_actions": ["top1_resolution", "abstain", "ask_feedback"],
            "feedback_type": "false_positive",
            "latency_ms": 15,
            "token_cost": 8,
            "logged_action": "top1_resolution",
        },
    ]


def test_load_replay_events_from_jsonl_builds_context_and_validates_actions(tmp_path: Path) -> None:
    replay_path = tmp_path / "feedback.jsonl"
    replay_path.write_text("\n".join(json.dumps(event) for event in _events()) + "\n", encoding="utf-8")

    events = load_replay_events(replay_path)

    assert len(events) == 2
    assert events[0]["event_id"] == "e1"
    assert events[0]["context"].top1_score == pytest.approx(0.9)
    assert events[0]["available_actions"] == ["top1_resolution", "abstain", "no_memory"]
    assert events[0]["gold_memory_id"] == "m1"


def test_replay_policy_is_deterministic_for_fixed_seed() -> None:
    reward_config = default_reward_config()
    policy = EpsilonGreedyPolicy(epsilon=0.5, seed=999)

    first = replay_policy(policy, _events(), reward_config, seed=42)
    second = replay_policy(policy, _events(), reward_config, seed=42)

    assert first["episodes"] == second["episodes"]
    assert first["metrics"] == second["metrics"]
    assert first["episode_count"] == 2
    assert "not a true counterfactual" in first["offline_limitation"]


def test_replay_multiple_policies_and_write_results(tmp_path: Path) -> None:
    results = replay_multiple_policies(
        {"static": StaticPolicy(), "epsilon": EpsilonGreedyPolicy(seed=3)},
        _events(),
        default_reward_config(),
        seeds=[1, 2],
    )

    assert results["seeds"] == [1, 2]
    assert len(results["results"]["static"]) == 2
    output_path = write_replay_results(results, tmp_path)

    assert output_path.exists()
    assert json.loads(output_path.read_text(encoding="utf-8"))["seeds"] == [1, 2]


def test_replay_empty_events_safe() -> None:
    result = replay_policy(StaticPolicy(), [], default_reward_config(), seed=0)

    assert result["episode_count"] == 0
    assert result["episodes"] == []
    assert result["metrics"]["average_reward"] == 0.0
