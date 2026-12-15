"""RSCB-MC in shadow mode: log the action it would take, never apply it.

Research module, off by default (``ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW``). For each
logged ``issue_match`` it builds the paper's ``full_rscb_mc`` controller, asks it
for an action over the FULL ranked candidate list and the baseline decision, and
writes one ``rl_policy_decisions`` row. It never calls ``apply_action``, never
updates the policy, and never changes what the server returns. It makes no claim
that RSCB-MC retrieves better than the baseline decision policy.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .rl.controller import RiskSensitiveMemoryController
    from .storage import IssueMemoryStore

_logger = logging.getLogger(__name__)

RSCB_MC_SHADOW_POLICY_NAME = "rscb_mc_shadow"
# Lock wait for the shadow insert: under another writer's lock the row is dropped
# after this many milliseconds instead of holding the request for the 5 s default.
SHADOW_WRITE_BUSY_TIMEOUT_MS = 50

# The same parameters as configs/rl/full_rscb_mc.json, as a parsed-JSON equal dict
# (the runtime cannot read configs/, install.sh does not ship it).
# tests/test_rscb_mc_shadow_mode.py guards drift by comparing the parsed dicts.
RSCB_MC_PARAMETERS: dict[str, Any] = {
    "dataset_dir": "data/paper_seed",
    "enabled_features": [
        "contextual_bandit",
        "risk_sensitive",
        "abstention",
        "session_guardrails"
    ],
    "method_name": "full_rscb_mc",
    "output_dir": "reports/paper/full_rscb_mc",
    "policy_parameters": {
        "abstention_bias": 0.8,
        "abstention_enabled": True,
        "actions": [
            "no_memory",
            "top1_resolution",
            "top3_summary",
            "high_precision_retrieval",
            "high_recall_retrieval",
            "abstain",
            "ask_feedback"
        ],
        "algorithm": "rscb_mc",
        "context_weight": 0.55,
        "contextual_l2": 0.001,
        "contextual_learning_rate": 0.05,
        "contextual_model_weight": 0.25,
        "contextual_reward_scale": 10.0,
        "contextual_risk_model_weight": 0.3,
        "entropy_fp_threshold": 0.14,
        "entropy_margin_threshold": 0.12,
        "entropy_safety_threshold": 0.75,
        "exploration": 0.05,
        "feature_names": [
            "top1_score",
            "top2_score",
            "score_margin",
            "candidate_entropy",
            "candidate_count",
            "family_confidence",
            "entity_match_ratio",
            "command_signature_match",
            "path_signature_match",
            "stack_signature_match",
            "session_rejection_count",
            "historical_acceptance_rate",
            "historical_false_positive_rate",
            "estimated_latency_ms",
            "estimated_token_cost",
            "token_budget_remaining"
        ],
        "lambda_cost": 0.1,
        "learned_fp_risk_weight": 0.5,
        "learned_fp_similarity_threshold": 0.35,
        "mu": 2.5,
        "rho": 0.5,
        "risk_confidence_penalty_weight": 0.035,
        "risk_sensitive": True,
        "rl_safety_bypass_enabled": True,
        "rl_trust_confidence_threshold": 0.45,
        "rl_trust_margin": 0.0,
        "rl_trust_min_updates": 2,
        "rl_trust_risk_threshold": 0.45,
        "rl_trust_value_threshold": 0.06,
        "safety_fp_threshold": 0.1,
        "safety_margin_threshold": 0.03,
        "safety_risk_weight": 1.35,
        "theoretical_exploration_weight": 0.04
    },
    "reward_parameters": {
        "alpha": 2.0,
        "beta": 1.0,
        "delta": 1.0,
        "eta": 0.001,
        "eta_latency": 0.001,
        "gamma": 4.0,
        "kappa": 0.5,
        "lambda": 0.01,
        "lambda_token": 0.01
    },
    "seed": 1701,
    "thresholds": {
        "abstain_score": 0.5,
        "ambiguous_score": 0.64,
        "match_score": 0.82,
        "max_false_positive_rate": 0.05,
        "min_score_margin": 0.1
    }
}

# The only keys a shadow row's state_json may hold: numeric features, ids, action keys
# and code-defined enums. Raw query text, file paths and memory payload text never enter.
SHADOW_STATE_KEYS: tuple[str, ...] = (
    "context",
    "baseline_decision_status",
    "available_actions",
    "candidate_ids",
    "reason",
    "trusted_rl_injection",
    "combined_safety_risk",
    "contextual_confidence",
    "contextual_safety_risk",
    "learned_false_positive_risk",
)
_NUMERIC_METADATA_KEYS: tuple[str, ...] = (
    "combined_safety_risk",
    "contextual_confidence",
    "contextual_safety_risk",
    "learned_false_positive_risk",
)
_CANDIDATE_ID = re.compile(r"^(candidate_)?\d+$")


def _as_float(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def _as_list(value: object) -> list[object]:
    return list(value) if isinstance(value, (list, tuple)) else []


def build_shadow_controller() -> RiskSensitiveMemoryController:
    """Build the controller exactly as the paper's replay path builds ``full_rscb_mc``.

    Same call chain as ``experiments/run_retrieval_eval.py:_rank_with_rscb_mc``:
    ``build_policy_by_name("full_rscb_mc", config, seed)`` then
    ``RiskSensitiveMemoryController(policy=policy)``. A fresh controller per call, so
    no posterior or RNG state can carry over between requests.
    """
    from .rl.comparison import build_policy_by_name
    from .rl.controller import RiskSensitiveMemoryController

    policy = build_policy_by_name(
        "full_rscb_mc", RSCB_MC_PARAMETERS, int(RSCB_MC_PARAMETERS["seed"])
    )
    return RiskSensitiveMemoryController(policy=policy)


def log_rscb_mc_shadow_decision(
    store: IssueMemoryStore,
    *,
    retrieval_event_id: int,
    ranked: Sequence[object],
    decision: Any,
    profile: Any,
) -> None:
    """Compute and store the RSCB-MC shadow action; any failure is logged and dropped."""
    try:
        from .rl.retrieval_adapter import candidates_to_context

        context = candidates_to_context(ranked, decision=decision, query_profile=profile)
        policy_decision = build_shadow_controller().decide(context, ranked)
        metadata = policy_decision.metadata
        state: dict[str, Any] = {
            "context": {key: float(value) for key, value in context.to_dict().items()},
            "baseline_decision_status": str(getattr(decision, "status", "")),
            "available_actions": [str(a) for a in _as_list(metadata.get("available_actions"))],
            "candidate_ids": [
                str(c)
                for c in _as_list(metadata.get("candidate_ids"))
                if _CANDIDATE_ID.match(str(c))
            ],
            "reason": str(policy_decision.reason),
            "trusted_rl_injection": metadata.get("trusted_rl_injection"),
        }
        for key in _NUMERIC_METADATA_KEYS:
            state[key] = _as_float(metadata.get(key))
        store.insert_rl_policy_decision(
            policy_name=RSCB_MC_SHADOW_POLICY_NAME,
            selected_action=policy_decision.action_key,
            state=state,
            action_scores=policy_decision.action_scores,
            selected_score=float(policy_decision.score),
            risk_estimate=_as_float(metadata.get("risk_estimate")),
            retrieval_event_id=retrieval_event_id,
            busy_timeout_ms=SHADOW_WRITE_BUSY_TIMEOUT_MS,
        )
    except Exception as exc:  # shadow work must never affect the match result
        _logger.warning(
            "rscb-mc shadow decision skipped for retrieval event %s: %s: %s",
            retrieval_event_id,
            type(exc).__name__,
            exc,
        )
