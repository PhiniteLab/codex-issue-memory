from __future__ import annotations

from codex_issue_memory.rl import RLContext, RLContextBuilder, ReplayEvent


def test_rl_context_vector_length_and_fixed_order() -> None:
    context = RLContextBuilder.from_candidate_scores(
        [0.9, 0.4, 0.1],
        family_confidence=0.8,
        entity_match_ratio=0.7,
        command_signature_match=0.6,
        path_signature_match=0.5,
        stack_signature_match=0.4,
        session_rejection_count=1,
        historical_acceptance_rate=0.75,
        historical_false_positive_rate=0.05,
        estimated_latency_ms=12,
        estimated_token_cost=30,
        token_budget_remaining=1000,
    )

    vector = context.to_vector()

    assert len(vector) == 16
    assert vector[0] == 0.9
    assert vector[1] == 0.4
    assert vector[2] == 0.5
    assert vector[4] == 3.0


def test_rl_context_to_dict_from_dict_roundtrip() -> None:
    context = RLContext(
        top1_score=0.9,
        top2_score=0.2,
        score_margin=0.7,
        candidate_entropy=0.4,
        candidate_count=2.0,
        family_confidence=0.8,
        entity_match_ratio=0.7,
        command_signature_match=0.6,
        path_signature_match=0.5,
        stack_signature_match=0.4,
        session_rejection_count=1.0,
        historical_acceptance_rate=0.75,
        historical_false_positive_rate=0.05,
        estimated_latency_ms=25.0,
        estimated_token_cost=40.0,
        token_budget_remaining=960.0,
    )

    assert RLContext.from_dict(context.to_dict()) == context


def test_builder_uses_safe_defaults_and_replay_event() -> None:
    empty = RLContextBuilder.safe_default_empty_context()
    assert empty.to_vector() == [0.0] * 16

    event = ReplayEvent(
        event_id="episode-1",
        candidate_scores=("0.6", None, "bad"),
        latency_ms=15.0,
        token_cost=25.0,
        token_budget_remaining=500.0,
    )
    context = RLContextBuilder.from_replay_event(event)

    assert context.top1_score == 0.6
    assert context.top2_score == 0.0
    assert context.candidate_count == 3.0
    assert context.estimated_latency_ms == 15.0
    assert context.estimated_token_cost == 25.0
