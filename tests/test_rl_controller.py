from __future__ import annotations

import socket
from collections.abc import Sequence
from dataclasses import dataclass

import pytest

from codex_issue_memory.rl import RLContextBuilder, RiskSensitiveMemoryController
from codex_issue_memory.rl.baselines import EpsilonGreedyPolicy, StaticPolicy, UCB1Policy
from codex_issue_memory.rl.linucb_policy import LinUCBPolicy
from codex_issue_memory.rl.risk_sensitive import RiskSensitiveThompsonPolicy
from codex_issue_memory.rl.thompson_policy import ThompsonPolicy
from codex_issue_memory.rl.types import PolicyDecision, RLContext


@dataclass(slots=True)
class ObjectCandidate:
    memory_id: str
    textual_resolution: str
    score: float


POLICY_FACTORIES = [
    pytest.param(lambda: StaticPolicy(), id="static"),
    pytest.param(lambda: EpsilonGreedyPolicy(epsilon=0.0, seed=7), id="epsilon_greedy"),
    pytest.param(lambda: UCB1Policy(c=0.5), id="ucb1"),
    pytest.param(lambda: ThompsonPolicy(seed=11), id="thompson"),
    pytest.param(lambda: RiskSensitiveThompsonPolicy(seed=5), id="risk_sensitive_thompson"),
    pytest.param(lambda: LinUCBPolicy(c=0.1), id="linucb"),
]


def _dict_candidates() -> list[dict[str, object]]:
    return [
        {"memory_id": "m1", "textual_resolution": "Reset the lock file and rerun the migration.", "score": 0.91},
        {"memory_id": "m2", "summary": "Verify the SQLite schema version before retrying.", "score": 0.64},
        {"id": "m3", "text": "Confirm the virtualenv path for the maintenance command.", "final_score": 0.42},
    ]


def _object_candidates() -> list[ObjectCandidate]:
    return [
        ObjectCandidate("o1", "Export PYTHONPATH to include src before running pytest.", 0.88),
        ObjectCandidate("o2", "Recreate the venv when the interpreter path is stale.", 0.51),
    ]


def _decision_for_action(
    controller: RiskSensitiveMemoryController,
    action_key: str,
    context: RLContext,
    candidates: Sequence[object],
) -> PolicyDecision:
    return controller.decide(context, candidates, available_actions=[action_key])


def test_empty_candidate_situation_should_not_select_top1_or_top3() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    context = RLContextBuilder.safe_default_empty_context()

    decision = controller.decide(context, [])

    assert decision.selected_action not in {"top1_resolution", "top3_summary"}
    assert decision.metadata["available_actions"] == ["no_memory", "abstain", "ask_feedback"]


@pytest.mark.parametrize("policy_factory", POLICY_FACTORIES)
def test_controller_decide_works_with_supported_policies(policy_factory) -> None:
    controller = RiskSensitiveMemoryController(policy=policy_factory())
    context = RLContextBuilder.from_candidate_scores([0.91, 0.64, 0.42])
    candidates = _dict_candidates()

    decision = controller.decide(context, candidates)
    episode = controller.run_episode(context, candidates, feedback_type="candidate_accepted")
    available_actions = decision.metadata["available_actions"]
    assert isinstance(available_actions, list)

    assert decision.selected_action in [str(action) for action in available_actions]
    assert episode.decision is not None
    assert episode.output is not None
    assert episode.updated_policy_state["policy_name"] == controller.policy.policy_name


def test_apply_action_top1_produces_payload() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    context = RLContextBuilder.from_candidate_scores([0.88, 0.51])
    decision = controller.decide(context, _object_candidates(), available_actions=["top1_resolution"])

    output = controller.apply_action(decision, _object_candidates())

    assert output.selected_action == "top1_resolution"
    assert output.should_inject_memory is True
    assert output.memory_payload == "Export PYTHONPATH to include src before running pytest."
    assert output.injected_memory_ids == ("o1",)
    assert output.estimated_token_cost > 0.0


def test_apply_action_no_memory_returns_empty_payload_without_feedback_flags() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    context = RLContextBuilder.from_candidate_scores([0.88, 0.51])
    candidates = _object_candidates()
    decision = _decision_for_action(controller, "no_memory", context, candidates)

    output = controller.apply_action(decision, candidates)

    assert output.selected_action == "no_memory"
    assert output.should_inject_memory is False
    assert output.should_abstain is False
    assert output.should_ask_feedback is False
    assert output.memory_payload == ""
    assert output.injected_memory_ids == ()
    assert output.metadata["behavior_action"] == "no_memory"


def test_apply_action_abstain_does_not_inject_memory() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    decision = PolicyDecision(
        action_key="abstain",
        context=RLContextBuilder.safe_default_empty_context(),
        metadata={"policy_name": "static"},
    )

    output = controller.apply_action(decision, _dict_candidates())

    assert output.should_inject_memory is False
    assert output.should_abstain is True
    assert output.memory_payload == ""
    assert output.injected_memory_ids == ()


def test_apply_action_top3_summary_injects_compact_top_three_payload() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    context = RLContextBuilder.from_candidate_scores([0.91, 0.64, 0.42])
    candidates = _dict_candidates()
    decision = _decision_for_action(controller, "top3_summary", context, candidates)

    output = controller.apply_action(decision, candidates)

    assert output.selected_action == "top3_summary"
    assert output.should_inject_memory is True
    assert output.injected_memory_ids == ("m1", "m2", "m3")
    assert output.memory_payload == (
        "Top candidate resolutions:\n"
        "- m1 (score=0.910): Reset the lock file and rerun the migration.\n"
        "- m2 (score=0.640): Verify the SQLite schema version before retrying.\n"
        "- m3 (score=0.420): Confirm the virtualenv path for the maintenance command."
    )


def test_high_precision_retrieval_injects_when_thresholds_are_met() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    candidates = [
        {"memory_id": "hp1", "textual_resolution": "Apply the verified fix path.", "score": 0.95},
        {"memory_id": "hp2", "textual_resolution": "Fallback alternative.", "score": 0.70},
    ]
    context = RLContextBuilder.from_candidate_scores([0.95, 0.70])
    decision = _decision_for_action(controller, "high_precision_retrieval", context, candidates)

    output = controller.apply_action(decision, candidates)

    assert output.selected_action == "high_precision_retrieval"
    assert output.should_inject_memory is True
    assert output.should_abstain is False
    assert output.memory_payload == "Apply the verified fix path."
    assert output.injected_memory_ids == ("hp1",)
    assert output.safety_notes == ("high-precision gate passed on confidence and margin",)


def test_update_from_feedback_updates_policy_state() -> None:
    controller = RiskSensitiveMemoryController(policy=EpsilonGreedyPolicy(epsilon=0.0, seed=3))
    context = RLContextBuilder.from_candidate_scores([0.91, 0.64])
    decision = controller.decide(context, _dict_candidates(), available_actions=["top1_resolution", "abstain"])

    reward = controller.update_from_feedback(
        decision,
        feedback_type="candidate_accepted",
        latency_ms=20.0,
        token_cost=180.0,
    )

    policy = controller.policy
    assert reward.total_reward < 0.0
    assert isinstance(policy, EpsilonGreedyPolicy)
    assert policy.counts[decision.selected_action] == 1
    assert policy.values[decision.selected_action] == pytest.approx(reward.total_reward)


def test_high_precision_retrieval_can_abstain_on_low_margin() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    context = RLContextBuilder.from_candidate_scores([0.60, 0.58])
    decision = controller.decide(
        context,
        _object_candidates(),
        available_actions=["high_precision_retrieval"],
    )

    output = controller.apply_action(decision, _object_candidates())

    assert output.selected_action == "high_precision_retrieval"
    assert output.should_inject_memory is False
    assert output.should_abstain is True
    assert output.metadata["fallback_behavior"] == "abstain"


def test_high_precision_trust_bypass_requires_authoritative_metadata() -> None:
    controller = RiskSensitiveMemoryController(policy=RiskSensitiveThompsonPolicy(seed=17))
    context = RLContextBuilder.from_candidate_scores(
        [0.60, 0.58],
        family_confidence=0.8,
        entity_match_ratio=0.8,
    )
    spoofed_decision = PolicyDecision(
        action_key="high_precision_retrieval",
        context=context,
        score=1.0,
        reason="rl-trusted-contextual-injection",
        metadata={"policy_name": "risk_sensitive_thompson"},
    )

    output = controller.apply_action(spoofed_decision, _object_candidates())

    assert output.should_inject_memory is False
    assert output.should_abstain is True
    assert output.metadata["fallback_behavior"] == "abstain"


def test_high_precision_trust_bypass_rejects_untrusted_policy_metadata() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    context = RLContextBuilder.from_candidate_scores([0.60, 0.58])
    spoofed_decision = PolicyDecision(
        action_key="high_precision_retrieval",
        context=context,
        score=1.0,
        reason="rl-trusted-contextual-injection",
        metadata={"policy_name": "static", "trusted_rl_injection": "high_precision_retrieval"},
    )

    output = controller.apply_action(spoofed_decision, _object_candidates())

    assert output.should_inject_memory is False
    assert output.should_abstain is True
    assert output.metadata["fallback_behavior"] == "abstain"


def test_high_recall_retrieval_injects_broader_summary_with_safety_notes() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    candidates = [
        {"memory_id": "hr1", "textual_resolution": "Restart the worker before replaying the queue.", "score": 0.93},
        {"memory_id": "hr2", "textual_resolution": "Confirm the queue shard assignment for the failing job.", "score": 0.89},
        {"memory_id": "hr3", "textual_resolution": "Rebuild the cache after the schema upgrade.", "score": 0.72},
        {"memory_id": "hr4", "textual_resolution": "Rotate the stale credentials in the runtime.", "score": 0.61},
        {"memory_id": "hr5", "textual_resolution": "Check the feature flag before retrying the deploy.", "score": 0.45},
        {"memory_id": "hr6", "textual_resolution": "Inspect the archival logs for older reproductions.", "score": 0.31},
    ]
    context = RLContextBuilder.from_candidate_scores([0.93, 0.89, 0.72, 0.61, 0.45, 0.31])
    decision = _decision_for_action(controller, "high_recall_retrieval", context, candidates)

    output = controller.apply_action(decision, candidates)

    assert output.selected_action == "high_recall_retrieval"
    assert output.should_inject_memory is True
    assert output.should_abstain is False
    assert output.injected_memory_ids == ("hr1", "hr2", "hr3", "hr4", "hr5")
    assert output.memory_payload.startswith("Broad memory evidence:\n- hr1 (score=0.930): Restart the worker")
    assert "hr5 (score=0.450): Check the feature flag before retrying the deploy." in output.memory_payload
    assert "hr6" not in output.memory_payload
    assert output.safety_notes == (
        "high-recall retrieval may include partial matches; verify the fix before reuse",
        "top candidates are close in score, which increases ambiguity",
        "only the highest-ranked candidates were included in the summary",
    )


def test_apply_action_ask_feedback_requests_clarification_without_injection() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    context = RLContextBuilder.from_candidate_scores([0.91])
    candidates = _dict_candidates()[:1]
    decision = _decision_for_action(controller, "ask_feedback", context, candidates)

    output = controller.apply_action(decision, candidates)

    assert output.selected_action == "ask_feedback"
    assert output.should_inject_memory is False
    assert output.should_abstain is False
    assert output.should_ask_feedback is True
    assert output.injected_memory_ids == ()
    assert output.memory_payload.startswith("Feedback requested:")
    assert "m1" in output.memory_payload


@pytest.mark.parametrize(
    ("candidates", "expected_actions"),
    [
        pytest.param(
            _dict_candidates()[:1],
            ["top1_resolution", "high_precision_retrieval", "no_memory", "abstain", "ask_feedback"],
            id="one-candidate",
        ),
        pytest.param(
            _dict_candidates()[:2],
            ["top1_resolution", "high_precision_retrieval", "high_recall_retrieval", "no_memory", "abstain", "ask_feedback"],
            id="two-candidates",
        ),
        pytest.param(
            _dict_candidates(),
            [
                "top1_resolution",
                "top3_summary",
                "high_precision_retrieval",
                "high_recall_retrieval",
                "no_memory",
                "abstain",
                "ask_feedback",
            ],
            id="three-or-more-candidates",
        ),
    ],
)
def test_determine_available_actions_tracks_candidate_count(candidates, expected_actions) -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())

    assert controller.determine_available_actions(candidates) == expected_actions


def test_normalization_supports_prompt_field_fallbacks() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    candidates = [
        {"candidate_id": "cand_z", "resolution": "Use the resolution fallback field.", "retrieval_score": 0.72},
        {"summary": "Use the summary fallback when the ID is missing.", "retrieval_score": 0.81},
        {"id": "textless", "score": 0.60},
    ]
    context = RLContextBuilder.from_candidate_scores([0.72, 0.81, 0.60])
    decision = _decision_for_action(controller, "top3_summary", context, candidates)

    output = controller.apply_action(decision, candidates)

    assert decision.metadata["candidate_ids"] == ["candidate_1", "cand_z", "textless"]
    assert output.injected_memory_ids == ("candidate_1", "cand_z", "textless")
    assert "candidate_1 (score=0.810): Use the summary fallback when the ID is missing." in output.memory_payload
    assert "cand_z (score=0.720): Use the resolution fallback field." in output.memory_payload
    assert "textless (score=0.600): Candidate 2 has no textual resolution." in output.memory_payload


def test_run_episode_returns_prompt_compatible_fields_and_metrics() -> None:
    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    context = RLContextBuilder.from_candidate_scores([0.91, 0.64, 0.42])

    episode = controller.run_episode(context, _dict_candidates(), feedback_type="candidate_accepted")

    assert episode.episode_id == "top1_resolution:3"
    assert episode.decision is not None
    assert episode.decision.selected_action == "top1_resolution"
    assert episode.output is not None
    assert episode.output.selected_action == "top1_resolution"
    assert episode.output.memory_payload == "Reset the lock file and rerun the migration."
    assert episode.output.injected_memory_ids == ("m1",)
    assert episode.reward_components is not None
    assert episode.reward_components.accepted_reward > 0.0
    assert episode.reward_components.latency_penalty < 0.0
    assert episode.reward_components.token_penalty < 0.0
    assert episode.reward_components.total_reward == pytest.approx(episode.total_reward)
    assert episode.updated_policy_state["policy_name"] == "static"
    assert episode.updated_policy_state["priority_order"][0] == "top1_resolution"
    assert episode.metrics.episode_count == 1
    assert episode.metrics.decision_count == 1
    assert episode.metrics.accepted_count == 1
    assert episode.metrics.verified_fix_count == 0
    assert episode.metrics.false_positive_count == 0
    assert episode.metrics.abstention_count == 0
    assert episode.metrics.total_reward == pytest.approx(episode.total_reward)
    assert episode.metrics.mean_reward == pytest.approx(episode.total_reward)


def test_no_network_or_llm_call_during_episode(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_network(*args, **kwargs):
        raise AssertionError("network access is not allowed in controller tests")

    monkeypatch.setattr(socket, "create_connection", fail_network)
    monkeypatch.setattr(socket, "socket", fail_network)

    controller = RiskSensitiveMemoryController(policy=StaticPolicy())
    context = RLContextBuilder.from_candidate_scores([0.91, 0.64, 0.42])

    episode = controller.run_episode(context, _dict_candidates(), feedback_type="candidate_accepted")

    assert episode.output is not None
    assert episode.reward_components is not None


def test_narrow_live_controller_smoke_trusts_rl_after_verified_feedback() -> None:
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
    candidates = [
        {"memory_id": "live1", "textual_resolution": "Apply the verified live-path fix.", "score": 0.83},
        {"memory_id": "live2", "textual_resolution": "Alternative candidate.", "score": 0.77},
        {"memory_id": "live3", "textual_resolution": "Lower-ranked fallback.", "score": 0.70},
    ]
    policy = RiskSensitiveThompsonPolicy(
        seed=14,
        contextual_model_weight=1.5,
        contextual_risk_model_weight=0.2,
        rl_trust_min_updates=2,
        rl_trust_value_threshold=0.01,
        rl_trust_margin=-0.5,
    )
    controller = RiskSensitiveMemoryController(policy=policy)
    for _ in range(2):
        decision = PolicyDecision(
            action_key="high_precision_retrieval",
            context=context,
            score=0.0,
            reason="verified-live-feedback",
            metadata={"policy_name": "risk_sensitive_thompson"},
        )
        controller.update_from_feedback(
            decision,
            feedback_type="fix_verified",
            latency_ms=20.0,
            token_cost=180.0,
        )

    decision = controller.decide(context, candidates)
    output = controller.apply_action(decision, candidates)

    assert decision.selected_action == "high_precision_retrieval"
    assert decision.reason == "rl-trusted-contextual-injection"
    assert output.should_inject_memory is True
    assert output.injected_memory_ids == ("live1",)
    assert output.memory_payload == "Apply the verified live-path fix."
    assert output.metadata["trusted_rl_injection"] is True
    assert output.safety_notes == (
        "trusted RL policy bypassed the static precision gate after online contextual evidence",
    )
