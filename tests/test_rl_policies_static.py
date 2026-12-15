from __future__ import annotations

from codex_issue_memory.rl import RLContextBuilder, available_default_actions
from codex_issue_memory.rl.baselines import StaticAbstentionPolicy, StaticPolicy


def _context(score_margin: float = 0.7, top1_score: float = 0.9):
    return RLContextBuilder.from_candidate_scores([top1_score, top1_score - score_margin])


def test_static_policy_selects_valid_priority_action() -> None:
    policy = StaticPolicy()
    decision = policy.select_action(_context(), available_default_actions())

    assert decision.selected_action == "top1_resolution"
    assert decision.selected_action in available_default_actions()
    assert decision.policy_name == "static"
    assert decision.context_vector == decision.context.to_vector()
    assert decision.selected_score == decision.action_scores[decision.selected_action]


def test_static_policy_is_deterministic() -> None:
    policy = StaticPolicy()
    context = _context()

    first = policy.select_action(context, available_default_actions())
    second = policy.select_action(context, available_default_actions())

    assert first.selected_action == second.selected_action
    assert first.action_scores == second.action_scores


def test_static_abstention_policy_abstains_on_low_margin() -> None:
    policy = StaticAbstentionPolicy(margin_threshold=0.2, top1_threshold=0.75)
    decision = policy.select_action(_context(score_margin=0.01, top1_score=0.8), available_default_actions())

    assert decision.selected_action == "abstain"
    assert decision.risk_estimate > 0.0


def test_static_abstention_policy_uses_top1_when_confident() -> None:
    policy = StaticAbstentionPolicy(margin_threshold=0.2, top1_threshold=0.75)
    decision = policy.select_action(_context(score_margin=0.4, top1_score=0.9), available_default_actions())

    assert decision.selected_action == "top1_resolution"
