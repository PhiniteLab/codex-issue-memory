from __future__ import annotations

from codex_issue_memory.rl import RLContextBuilder, available_default_actions, compute_reward
from codex_issue_memory.rl.oracle import OracleUpperBoundPolicy


def test_oracle_expected_decision_abstain_selects_abstain() -> None:
    context = RLContextBuilder.from_candidate_scores([0.4, 0.39])
    policy = OracleUpperBoundPolicy(experiment_mode=True)
    decision = policy.select_action_with_metadata(
        context,
        available_default_actions(),
        {"expected_decision": "abstain"},
    )

    assert decision.selected_action == "abstain"
    assert decision.policy_name == "oracle_upper_bound"
    assert "offline benchmark only" in str(decision.metadata["production_guard"])


def test_oracle_with_gold_selects_memory_action() -> None:
    context = RLContextBuilder.from_candidate_scores([0.95, 0.2])
    policy = OracleUpperBoundPolicy(experiment_mode=True)
    decision = policy.select_action_with_metadata(
        context,
        available_default_actions(),
        {"gold_memory_id": "mem-1"},
    )

    assert decision.selected_action in {
        "top1_resolution",
        "high_precision_retrieval",
        "top3_summary",
        "high_recall_retrieval",
    }


def test_oracle_update_is_noop_and_action_valid_without_experiment_flag() -> None:
    context = RLContextBuilder.from_candidate_scores([0.95, 0.2])
    policy = OracleUpperBoundPolicy(experiment_mode=False)
    decision = policy.select_action_with_metadata(
        context,
        available_default_actions(),
        {"gold_memory_id": "mem-1"},
    )
    policy.update(decision, compute_reward("candidate_accepted"))

    assert decision.selected_action in available_default_actions()
    assert decision.selected_action == "abstain"
