from __future__ import annotations

from codex_issue_memory.rl import RLContextBuilder, available_default_actions, compute_reward
from codex_issue_memory.rl.baselines import UCB1Policy


def test_ucb1_tries_untried_actions_in_deterministic_order() -> None:
    context = RLContextBuilder.from_candidate_scores([0.7, 0.3])
    actions = available_default_actions()
    policy = UCB1Policy(c=1.0)
    tried: list[str] = []

    for _ in range(3):
        decision = policy.select_action(context, actions)
        tried.append(decision.selected_action)
        policy.update(decision, compute_reward("implicit_ignore"))

    assert tried == actions[:3]
    assert all(action in actions for action in tried)


def test_ucb1_selects_valid_action_after_updates() -> None:
    context = RLContextBuilder.from_candidate_scores([0.7, 0.3])
    actions = available_default_actions()
    policy = UCB1Policy(c=0.5)
    for _ in actions:
        decision = policy.select_action(context, actions)
        policy.update(decision, compute_reward("candidate_accepted"))

    decision = policy.select_action(context, actions)

    assert decision.selected_action in actions
    assert decision.policy_name == "ucb1"
