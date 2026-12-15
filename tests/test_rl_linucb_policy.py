from __future__ import annotations

from codex_issue_memory.rl import RLContextBuilder, available_default_actions, compute_reward
from codex_issue_memory.rl.linucb_policy import LinUCBPolicy


def test_linucb_selects_valid_action_using_context_vector() -> None:
    context = RLContextBuilder.from_candidate_scores([0.9, 0.1], family_confidence=0.8)
    actions = available_default_actions()
    policy = LinUCBPolicy(c=0.1)
    decision = policy.select_action(context, actions)

    assert decision.selected_action in actions
    assert len(decision.context_vector) == 16
    assert decision.policy_name == "linucb"


def test_linucb_update_changes_contextual_score() -> None:
    context = RLContextBuilder.from_candidate_scores([0.9, 0.1], family_confidence=0.8)
    policy = LinUCBPolicy(c=0.0)
    actions = ["top1_resolution", "abstain"]
    decision = policy.select_action(context, actions)
    before = decision.action_scores[decision.selected_action]

    policy.update(decision, compute_reward("candidate_accepted"))
    after = policy.select_action(context, actions).action_scores[decision.selected_action]

    assert policy.counts[decision.selected_action] == 1
    assert after != before
