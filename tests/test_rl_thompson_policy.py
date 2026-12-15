from __future__ import annotations

from codex_issue_memory.rl import RLContextBuilder, available_default_actions, compute_reward
from codex_issue_memory.rl.thompson_policy import ThompsonPolicy


def test_thompson_selects_valid_action_and_seed_deterministic() -> None:
    context = RLContextBuilder.from_candidate_scores([0.6, 0.2])
    actions = available_default_actions()
    first = ThompsonPolicy(seed=11).select_action(context, actions)
    second = ThompsonPolicy(seed=11).select_action(context, actions)

    assert first.selected_action in actions
    assert first.selected_action == second.selected_action
    assert first.action_scores == second.action_scores


def test_thompson_posterior_updates_success_and_failure() -> None:
    context = RLContextBuilder.from_candidate_scores([0.6, 0.2])
    policy = ThompsonPolicy(seed=3)
    decision = policy.select_action(context, available_default_actions())
    action = decision.selected_action

    policy.update(decision, compute_reward("candidate_accepted"))
    assert policy.alpha[action] == 2.0

    policy.update(decision, compute_reward("false_positive"))
    assert policy.beta[action] == 2.0
