from __future__ import annotations

from codex_issue_memory.rl import RLContextBuilder, available_default_actions, compute_reward
from codex_issue_memory.rl.types import PolicyDecision
from codex_issue_memory.rl.risk_sensitive import RiskSensitiveThompsonPolicy


def test_risk_sensitive_selects_valid_action() -> None:
    context = RLContextBuilder.from_candidate_scores([0.9, 0.4])
    actions = available_default_actions()
    policy = RiskSensitiveThompsonPolicy(seed=5)
    decision = policy.select_action(context, actions)

    assert decision.selected_action in actions
    assert decision.policy_name == "risk_sensitive_thompson"
    assert 0.0 <= decision.risk_estimate <= 1.0


def test_risk_sensitive_thompson_penalizes_false_positive_history() -> None:
    context = RLContextBuilder.from_candidate_scores([0.9, 0.4])
    actions = available_default_actions()
    policy = RiskSensitiveThompsonPolicy(seed=5, mu=3.0)
    action = "top1_resolution"
    before = policy._score_action(action)
    decision = policy.select_action(context, actions)
    false_positive_decision = type(decision)(
        action_key=action,
        context=decision.context,
        score=decision.score,
        reason=decision.reason,
        metadata=decision.metadata,
    )

    policy.update(false_positive_decision, compute_reward("false_positive"))
    after = policy._score_action(action)

    assert policy.false_positive_mean(action) > 0.5
    assert after < before


def test_risk_sensitive_seed_reset_deterministic_state() -> None:
    policy = RiskSensitiveThompsonPolicy(seed=9)
    policy.reset(seed=9)

    assert policy.to_dict()["seed"] == 9
    assert policy.quality_mean("top1_resolution") == 0.5


def test_risk_sensitive_from_dict_parses_false_bypass_string() -> None:
    policy = RiskSensitiveThompsonPolicy.from_dict({"rl_safety_bypass_enabled": "false"})

    assert policy.rl_safety_bypass_enabled is False


def test_theoretical_confidence_bounds_shrink_after_observations() -> None:
    context = RLContextBuilder.from_candidate_scores([0.9, 0.4])
    policy = RiskSensitiveThompsonPolicy(
        seed=16,
        theoretical_exploration_weight=0.1,
        risk_confidence_penalty_weight=0.1,
    )
    initial_bonus = policy.ucb_confidence_bonus("top1_resolution")
    initial_risk_penalty = policy.risk_confidence_penalty("top1_resolution")
    for _ in range(3):
        decision = PolicyDecision(
            action_key="top1_resolution",
            context=context,
            score=0.0,
            reason="test-observation",
            metadata={"policy_name": "risk_sensitive_thompson"},
        )
        policy.update(decision, compute_reward("fix_verified"))

    assert policy.action_observation_count("top1_resolution") > 0.0
    assert policy.ucb_confidence_bonus("top1_resolution") < initial_bonus
    assert policy.risk_confidence_penalty("top1_resolution") < initial_risk_penalty


def test_risk_sensitive_wrong_abstain_updates_quality_failure() -> None:
    context = RLContextBuilder.from_candidate_scores([0.2, 0.19])
    policy = RiskSensitiveThompsonPolicy(seed=12)
    decision = policy.select_action(context, ["abstain"])

    policy.update(decision, compute_reward("wrong_abstain"))

    assert policy.quality_mean("abstain") < 0.5


def test_verified_fix_updates_adoption_as_successful_reuse() -> None:
    context = RLContextBuilder.from_candidate_scores([0.9, 0.4])
    policy = RiskSensitiveThompsonPolicy(seed=6)
    decision = PolicyDecision(
        action_key="top1_resolution",
        context=context,
        score=0.0,
        reason="test-verified-fix",
        metadata={"policy_name": "risk_sensitive_thompson"},
    )

    policy.update(decision, compute_reward("fix_verified"))

    assert policy.quality_mean("top1_resolution") > 0.5
    assert policy.adoption_mean("top1_resolution") > 0.5
    assert policy.false_positive_mean("top1_resolution") < 0.5


def test_contextual_safety_override_abstains_on_ambiguous_false_positive_history() -> None:
    context = RLContextBuilder.from_candidate_scores(
        [0.51, 0.50, 0.49],
        family_confidence=0.2,
        entity_match_ratio=0.2,
        historical_false_positive_rate=0.25,
    )
    policy = RiskSensitiveThompsonPolicy(seed=7)

    decision = policy.select_action(context, available_default_actions())

    assert decision.selected_action == "abstain"
    assert decision.reason == "contextual-safety-abstention"
    contextual_safety_risk = decision.metadata["contextual_safety_risk"]
    combined_safety_risk = decision.metadata["combined_safety_risk"]
    assert isinstance(contextual_safety_risk, (int, float))
    assert isinstance(combined_safety_risk, (int, float))
    assert contextual_safety_risk > 0.0
    assert combined_safety_risk >= contextual_safety_risk


def test_contextual_safety_override_uses_safe_fallback_order() -> None:
    context = RLContextBuilder.from_candidate_scores([0.51, 0.50], historical_false_positive_rate=0.25)
    policy = RiskSensitiveThompsonPolicy(seed=7)

    decision = policy.select_action(context, ["top1_resolution", "no_memory", "ask_feedback"])

    assert decision.selected_action == "no_memory"
    assert decision.reason == "contextual-safety-abstention"


def test_low_margin_without_false_positive_history_is_not_hard_override() -> None:
    context = RLContextBuilder.from_candidate_scores([0.51, 0.50], historical_false_positive_rate=0.0)
    policy = RiskSensitiveThompsonPolicy(seed=7)

    decision = policy.select_action(context, available_default_actions())

    assert decision.reason != "contextual-safety-abstention"


def test_high_confidence_match_still_injects_memory() -> None:
    context = RLContextBuilder.from_candidate_scores(
        [0.95, 0.2],
        family_confidence=0.9,
        entity_match_ratio=0.9,
        command_signature_match=1.0,
        path_signature_match=1.0,
        stack_signature_match=1.0,
        historical_acceptance_rate=0.8,
        historical_false_positive_rate=0.0,
    )
    policy = RiskSensitiveThompsonPolicy(seed=8)

    decision = policy.select_action(context, available_default_actions())

    assert decision.selected_action in {
        "top1_resolution",
        "top3_summary",
        "high_precision_retrieval",
        "high_recall_retrieval",
    }
    assert decision.reason != "contextual-safety-abstention"


def test_learned_false_positive_centroid_can_trigger_safety_override() -> None:
    context = RLContextBuilder.from_candidate_scores(
        [0.62, 0.60, 0.58],
        family_confidence=0.25,
        entity_match_ratio=0.25,
        historical_false_positive_rate=0.0,
    )
    policy = RiskSensitiveThompsonPolicy(
        seed=9,
        learned_fp_risk_weight=1.0,
        learned_fp_similarity_threshold=0.05,
    )
    unsafe_decision = PolicyDecision(
        action_key="top1_resolution",
        context=context,
        score=0.0,
        reason="test-injection",
        metadata={"policy_name": "risk_sensitive_thompson"},
    )

    policy.update(unsafe_decision, compute_reward("false_positive"))
    decision = policy.select_action(context, available_default_actions())

    assert policy.learned_false_positive_risk(context) > 0.05
    assert decision.selected_action == "abstain"
    assert decision.reason == "contextual-safety-abstention"


def test_risk_sensitive_serializes_contextual_safety_state() -> None:
    context = RLContextBuilder.from_candidate_scores([0.62, 0.60], historical_false_positive_rate=0.0)
    policy = RiskSensitiveThompsonPolicy(seed=10, context_weight=0.7, learned_fp_similarity_threshold=0.05)
    decision = PolicyDecision(
        action_key="top1_resolution",
        context=context,
        score=0.0,
        reason="test-injection",
        metadata={"policy_name": "risk_sensitive_thompson"},
    )
    policy.update(decision, compute_reward("false_positive"))

    restored = RiskSensitiveThompsonPolicy.from_dict(policy.to_dict())

    assert restored.context_weight == 0.7
    assert restored.learned_fp_similarity_threshold == 0.05
    assert restored.context_fp_count == policy.context_fp_count
    assert len(restored.context_fp_centroid) == 16
    assert restored.context_fp_centroid == policy.context_fp_centroid


def test_online_contextual_model_learns_action_specific_reward_and_risk() -> None:
    context = RLContextBuilder.from_candidate_scores(
        [0.94, 0.3],
        family_confidence=0.9,
        entity_match_ratio=0.85,
        command_signature_match=1.0,
        path_signature_match=1.0,
        stack_signature_match=1.0,
    )
    policy = RiskSensitiveThompsonPolicy(seed=11, contextual_learning_rate=0.2)
    positive_decision = PolicyDecision(
        action_key="high_precision_retrieval",
        context=context,
        score=0.0,
        reason="test-positive",
        metadata={"policy_name": "risk_sensitive_thompson"},
    )
    unsafe_decision = PolicyDecision(
        action_key="high_recall_retrieval",
        context=context,
        score=0.0,
        reason="test-false-positive",
        metadata={"policy_name": "risk_sensitive_thompson"},
    )

    policy.update(positive_decision, compute_reward("fix_verified"))
    policy.update(unsafe_decision, compute_reward("false_positive"))

    assert policy.contextual_action_value("high_precision_retrieval", context) > 0.0
    assert policy.contextual_action_risk("high_recall_retrieval", context) > 0.5
    assert policy.contextual_action_risk("top1_resolution", context) == 0.0
    assert policy.context_update_counts["high_precision_retrieval"] == 1
    assert policy.context_update_counts["high_recall_retrieval"] == 1


def test_contextual_model_state_serializes_and_reset_clears() -> None:
    context = RLContextBuilder.from_candidate_scores([0.94, 0.3])
    policy = RiskSensitiveThompsonPolicy(seed=13, contextual_learning_rate=0.2)
    decision = PolicyDecision(
        action_key="top1_resolution",
        context=context,
        score=0.0,
        reason="test-positive",
        metadata={"policy_name": "risk_sensitive_thompson"},
    )

    policy.update(decision, compute_reward("fix_verified"))
    restored = RiskSensitiveThompsonPolicy.from_dict(policy.to_dict())

    assert len(restored.context_reward_weights["top1_resolution"]) == 17
    assert restored.context_update_counts["top1_resolution"] == 1
    assert restored.contextual_action_value("top1_resolution", context) > 0.0

    restored.reset(seed=13)

    assert restored.context_update_counts["top1_resolution"] == 0
    assert restored.contextual_action_value("top1_resolution", context) == 0.0


def test_rl_trust_bypasses_hard_safety_after_positive_contextual_evidence() -> None:
    context = RLContextBuilder.from_candidate_scores(
        [0.83, 0.77, 0.70],
        family_confidence=0.83,
        entity_match_ratio=0.77,
        command_signature_match=1.0,
        path_signature_match=1.0,
        stack_signature_match=1.0,
        historical_acceptance_rate=0.66,
        historical_false_positive_rate=0.21,
    )
    policy = RiskSensitiveThompsonPolicy(
        seed=14,
        contextual_model_weight=1.5,
        contextual_risk_model_weight=0.2,
        rl_trust_min_updates=2,
        rl_trust_value_threshold=0.01,
        rl_trust_margin=-0.5,
    )
    for _ in range(2):
        decision = PolicyDecision(
            action_key="high_precision_retrieval",
            context=context,
            score=0.0,
            reason="test-positive",
            metadata={"policy_name": "risk_sensitive_thompson"},
        )
        policy.update(decision, compute_reward("fix_verified"))

    selected = policy.select_action(context, available_default_actions())

    assert selected.selected_action == "high_precision_retrieval"
    assert selected.reason == "rl-trusted-contextual-injection"
    assert selected.metadata["trusted_rl_injection"] == "high_precision_retrieval"
