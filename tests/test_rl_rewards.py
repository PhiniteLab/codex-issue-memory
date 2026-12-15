from __future__ import annotations

from codex_issue_memory.rl import (
    compute_reward,
    default_reward_config,
    false_positive_sensitive_reward_config,
)


def test_default_reward_config_is_false_positive_sensitive() -> None:
    config = default_reward_config()

    assert config.gamma > config.alpha > config.beta
    assert config.gamma > config.beta


def test_false_positive_penalty_greater_than_accepted_reward() -> None:
    accepted = compute_reward("candidate_accepted")
    false_positive = compute_reward("false_positive")

    assert abs(false_positive.false_positive_penalty) > accepted.accepted_reward
    assert false_positive.total_reward < accepted.total_reward


def test_reward_decomposition_correct() -> None:
    reward = compute_reward("fix_verified", latency_cost=100.0, token_cost=10.0)

    assert reward.verified_fix_reward == 2.0
    assert reward.accepted_reward == 1.0
    assert reward.correct_abstain_reward == 0.0
    assert reward.false_positive_penalty == 0.0
    assert reward.rejected_penalty == 0.0
    assert reward.latency_penalty == -0.1
    assert reward.token_penalty == -0.1
    assert reward.total_reward == 2.8


def test_wrong_abstain_negative() -> None:
    reward = compute_reward("wrong_abstain")

    assert reward.rejected_penalty < 0.0
    assert reward.total_reward < 0.0


def test_correct_abstain_positive_component() -> None:
    reward = compute_reward("correct_abstain")

    assert reward.correct_abstain_reward > 0.0
    assert reward.total_reward > 0.0


def test_false_positive_sensitive_config_increases_gamma() -> None:
    default = default_reward_config()
    sensitive = false_positive_sensitive_reward_config()

    assert sensitive.gamma > default.gamma
    assert sensitive.gamma > sensitive.alpha > sensitive.beta
