from __future__ import annotations

from codex_issue_memory.rl import RLContextBuilder, available_default_actions, compute_reward
from codex_issue_memory.rl.baselines import EpsilonGreedyPolicy


def test_epsilon_greedy_selects_valid_action_and_seed_deterministic() -> None:
    context = RLContextBuilder.from_candidate_scores([0.8, 0.2])
    actions = available_default_actions()
    first = EpsilonGreedyPolicy(epsilon=1.0, seed=7).select_action(context, actions)
    second = EpsilonGreedyPolicy(epsilon=1.0, seed=7).select_action(context, actions)

    assert first.selected_action in actions
    assert first.selected_action == second.selected_action
    assert first.action_scores == second.action_scores


def test_epsilon_greedy_update_changes_action_value() -> None:
    context = RLContextBuilder.from_candidate_scores([0.8, 0.2])
    policy = EpsilonGreedyPolicy(epsilon=0.0, seed=1)
    decision = policy.select_action(context, available_default_actions())

    policy.update(decision, compute_reward("candidate_accepted"))

    assert policy.counts[decision.selected_action] == 1
    assert policy.values[decision.selected_action] > 0.0
