#!/usr/bin/env python3
"""Stage 13 deterministic ablation study for RSCB-MC.

The study combines the Stage 08 retrieval benchmark with the Stage 10/11
feedback replay proxy.  It is intentionally stdlib-only plus in-repository
helpers, performs no network or LLM calls, and preserves the package/import root
``codex_issue_memory``.

Unsupported components are emitted as explicit ``not_applicable`` rows rather
than being skipped.  Reward and action outcomes remain offline replay proxies;
they are useful for reproducible paper tables, not causal live counterfactuals.
"""

from __future__ import annotations

import argparse
import copy
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for candidate in (ROOT, SRC):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from codex_issue_memory.evaluation.io import ensure_dir, write_csv, write_json  # noqa: E402
from codex_issue_memory.evaluation.metrics import (  # noqa: E402
    average_reward,
    correct_abstention_rate,
    cumulative_reward,
    false_positive_rate,
    mean_latency_ms,
    mean_reciprocal_rank,
    mean_token_cost,
    recall_at_k,
    regret_proxy_vs_oracle,
    risk_adjusted_utility,
)
from codex_issue_memory.evaluation.statistics import (  # noqa: E402
    format_mean_ci,
    summarize_mean_ci,
)
from codex_issue_memory.rl.actions import validate_action  # noqa: E402
from codex_issue_memory.rl.off_policy_eval import OFFLINE_LIMITATION_NOTE  # noqa: E402
from codex_issue_memory.rl.replay import load_replay_events  # noqa: E402
from codex_issue_memory.rl.types import PolicyDecision, RewardComponents, RewardConfig, RLContext  # noqa: E402
from experiments.run_algorithm_comparison import (  # noqa: E402
    INJECTION_ACTIONS,
    _event_mapping,
    _is_non_injection,
    _latency_for_action,
    _round_metric,
    _safe_float,
    _select_action,
    _token_cost_for_action,
    _validated_actions,
    build_experiment_policy,
    derive_feedback_type,
    load_method_configs,
    parse_seeds,
    require_method_configs,
    reward_config_from_method_config,
)
from experiments.run_retrieval_eval import (  # noqa: E402
    MemoryRecord,
    QueryRecord,
    _overlap_score,
    load_memories,
    load_queries,
)

ABLATION_VARIANTS: tuple[str, ...] = (
    "full_rscb_mc",
    "minus_hashed_retrieval",
    "minus_failure_family_features",
    "minus_entity_features",
    "minus_session_memory",
    "minus_preference_rules",
    "minus_abstention",
    "minus_contextual_bandit",
    "minus_false_positive_penalty",
    "minus_risk_sensitive_objective",
    "minus_token_cost_penalty",
    "minus_safe_override",
    "static_hybrid_only",
    "oracle_upper_bound",
)

METRICS: tuple[str, ...] = (
    "Recall@1",
    "Recall@3",
    "MRR",
    "false_positive_rate",
    "correct_abstention_rate",
    "average_reward",
    "cumulative_reward",
    "regret_proxy_vs_oracle",
    "risk_adjusted_utility",
    "mean_latency_ms",
    "mean_token_cost",
)

RESULT_FIELDS: tuple[str, ...] = (
    "variant",
    "status",
    *METRICS,
    "episode_count",
    "query_count",
    "seeds",
    "notes",
)

CI_FIELDS: tuple[str, ...] = (
    "variant",
    "metric",
    "status",
    "n",
    "mean",
    "ci_low",
    "ci_high",
    "mean_ci",
    "confidence",
    "n_resamples",
    "notes",
)

DEFAULT_SEEDS: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9)
CONFIDENCE = 0.95
BOOTSTRAP_RESAMPLES = 1000
UNSUPPORTED_REASONS: dict[str, str] = {
    "minus_preference_rules": (
        "not_applicable: Stage 10/11 replay and Stage 08 retrieval files do not "
        "contain preference-rule overlays, so removing them would not measure an implemented component."
    ),
    "minus_safe_override": (
        "not_applicable: the offline RSCB-MC replay policy used by Stage 10/11 does not expose "
        "the ranker SafeOverridePolicy state or promotion decisions."
    ),
}


def _ablation_status(variant: str) -> str:
    return "not_applicable" if variant in UNSUPPORTED_REASONS else "applicable"


def _clone_config(config: Mapping[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(dict(config))


def _policy_params(config: dict[str, Any]) -> dict[str, Any]:
    raw = config.setdefault("policy_parameters", {})
    if not isinstance(raw, dict):
        config["policy_parameters"] = {}
    return config["policy_parameters"]  # type: ignore[return-value]


def _reward_params(config: dict[str, Any]) -> dict[str, Any]:
    raw = config.setdefault("reward_parameters", {})
    if not isinstance(raw, dict):
        config["reward_parameters"] = {}
    return config["reward_parameters"]  # type: ignore[return-value]


def _config_for_variant(
    variant: str,
    configs: Mapping[str, Mapping[str, Any]],
    default_config: Mapping[str, Any],
) -> tuple[str, dict[str, Any], str]:
    if variant == "oracle_upper_bound":
        return "oracle_upper_bound", _clone_config(configs.get("full_rscb_mc", default_config)), "offline oracle upper bound"
    if variant == "static_hybrid_only":
        return "static_hybrid", _clone_config(configs.get("static_hybrid", default_config)), "static hybrid policy only"
    if variant == "minus_contextual_bandit":
        config = _clone_config(configs.get("risk_sensitive_thompson", configs.get("full_rscb_mc", default_config)))
        return "risk_sensitive_thompson", config, "uses risk-sensitive non-contextual Thompson policy in place of the full RSCB-MC wrapper"

    config = _clone_config(configs.get("full_rscb_mc", default_config))
    notes: list[str] = []
    if variant == "minus_false_positive_penalty":
        _reward_params(config)["gamma"] = 0.0
        notes.append("false-positive reward penalty gamma set to 0 in the ablation reward proxy")
    elif variant == "minus_risk_sensitive_objective":
        params = _policy_params(config)
        params["mu"] = 0.0
        params["rho"] = 0.0
        notes.append("risk-sensitive false-positive/adoption terms disabled in policy score")
    elif variant == "minus_token_cost_penalty":
        _reward_params(config)["lambda_token"] = 0.0
        _reward_params(config)["lambda"] = 0.0
        _policy_params(config)["lambda_cost"] = 0.0
        notes.append("token-cost reward and policy cost penalties set to 0")
    elif variant == "minus_abstention":
        notes.append("explicit abstention and other non-injection actions removed from the replay action set")
    elif variant == "minus_hashed_retrieval":
        notes.append("command/path/stack signature context features zeroed and retrieval query signatures suppressed")
    elif variant == "minus_failure_family_features":
        notes.append("failure-family retrieval and replay features zeroed")
    elif variant == "minus_entity_features":
        notes.append("entity-match replay feature zeroed; Stage 08 lexical retrieval has no separate entity channel")
    elif variant == "minus_session_memory":
        notes.append("session rejection feature zeroed")
    elif variant == "full_rscb_mc":
        notes.append("full RSCB-MC replay proxy")
    return "full_rscb_mc", config, "; ".join(notes)


def _reward_config_allowing_zero_penalties(config: Mapping[str, Any]) -> RewardConfig:
    params = config.get("reward_parameters")
    raw = params if isinstance(params, Mapping) else {}
    defaults = reward_config_from_method_config(config)
    return RewardConfig(
        alpha=_safe_float(raw.get("alpha"), defaults.alpha),
        beta=_safe_float(raw.get("beta"), defaults.beta),
        kappa=_safe_float(raw.get("kappa"), defaults.kappa),
        gamma=_safe_float(raw.get("gamma"), defaults.gamma),
        delta=_safe_float(raw.get("delta"), defaults.delta),
        eta=_safe_float(raw.get("eta", raw.get("eta_latency")), defaults.eta),
        lambda_token=_safe_float(raw.get("lambda_token", raw.get("lambda")), defaults.lambda_token),
    )


def _compute_ablation_reward(
    feedback_type: str,
    *,
    latency_cost: float,
    token_cost: float,
    config: RewardConfig,
) -> RewardComponents:
    verified_fix = feedback_type == "fix_verified"
    accepted = feedback_type in {"fix_verified", "candidate_accepted"}
    correct_abstain = feedback_type == "correct_abstain"
    false_positive = feedback_type == "false_positive"
    rejected = feedback_type in {"candidate_rejected", "wrong_abstain"}
    verified_fix_reward = float(config.alpha) if verified_fix else 0.0
    accepted_reward = float(config.beta) if accepted else 0.0
    correct_abstain_reward = float(config.kappa) if correct_abstain else 0.0
    false_positive_penalty = -float(config.gamma) if false_positive else 0.0
    rejected_penalty = -float(config.delta) if rejected else 0.0
    latency_penalty = -float(config.eta) * max(float(latency_cost), 0.0)
    token_penalty = -float(config.lambda_token) * max(float(token_cost), 0.0)
    total_reward = (
        verified_fix_reward
        + accepted_reward
        + correct_abstain_reward
        + false_positive_penalty
        + rejected_penalty
        + latency_penalty
        + token_penalty
    )
    return RewardComponents(
        verified_fix_reward=verified_fix_reward,
        accepted_reward=accepted_reward,
        correct_abstain_reward=correct_abstain_reward,
        false_positive_penalty=false_positive_penalty,
        rejected_penalty=rejected_penalty,
        latency_penalty=latency_penalty,
        token_penalty=token_penalty,
        total_reward=total_reward,
    )


def _context_from_event(event: Mapping[str, Any]) -> RLContext:
    context = event.get("context")
    if isinstance(context, RLContext):
        return context
    context_features = event.get("context_features")
    if isinstance(context_features, Mapping):
        return RLContext.from_dict(context_features)
    return RLContext.from_dict({})


def _context_for_variant(context: RLContext, variant: str) -> RLContext:
    data = context.to_dict()
    if variant == "minus_hashed_retrieval":
        for key in ("command_signature_match", "path_signature_match", "stack_signature_match"):
            data[key] = 0.0
    elif variant == "minus_failure_family_features":
        data["family_confidence"] = 0.0
    elif variant == "minus_entity_features":
        data["entity_match_ratio"] = 0.0
    elif variant == "minus_session_memory":
        data["session_rejection_count"] = 0.0
    return RLContext.from_dict(data)


def _actions_for_variant(event: Mapping[str, Any], variant: str) -> list[str]:
    raw_actions = event.get("available_actions", [])
    if not isinstance(raw_actions, Sequence) or isinstance(raw_actions, (str, bytes)):
        raw_actions = []
    actions = _validated_actions([str(action) for action in raw_actions])
    if variant == "minus_abstention":
        injection_actions = [action for action in actions if action in INJECTION_ACTIONS]
        if injection_actions:
            return injection_actions
    return actions


def _is_abstention_for_metrics(action_key: str) -> bool:
    return _is_non_injection(action_key)


def _replay_variant_seed(
    variant: str,
    events: Sequence[Mapping[str, Any]],
    configs: Mapping[str, Mapping[str, Any]],
    default_config: Mapping[str, Any],
    *,
    seed: int,
) -> dict[str, float]:
    method, config, _note = _config_for_variant(variant, configs, default_config)
    policy = build_experiment_policy(method, config, int(seed))
    if hasattr(policy, "reset"):
        policy.reset(int(seed))
    reward_config = _reward_config_allowing_zero_penalties(config)

    rewards: list[float] = []
    false_positive_flags: list[bool] = []
    abstention_flags: list[bool] = []
    should_abstain_flags: list[bool] = []
    latencies: list[float] = []
    token_costs: list[float] = []

    for event in events:
        context = _context_for_variant(_context_from_event(event), variant)
        actions = _actions_for_variant(event, variant)
        metadata = dict(_event_mapping(event))
        decision: PolicyDecision = _select_action(policy, context, actions, metadata)
        selected_action = decision.action_key
        validate_action(selected_action)
        derived_feedback = derive_feedback_type(selected_action, event)
        latency_ms = _latency_for_action(selected_action, event)
        token_cost = _token_cost_for_action(selected_action, event)
        reward = _compute_ablation_reward(
            derived_feedback,
            latency_cost=latency_ms,
            token_cost=token_cost,
            config=reward_config,
        )
        policy.update(decision, reward)
        rewards.append(float(reward.total_reward))
        false_positive_flags.append(derived_feedback == "false_positive")
        abstention_flags.append(_is_abstention_for_metrics(selected_action))
        should_abstain_flags.append(str(event.get("expected_decision", metadata.get("expected_decision", ""))) == "abstain")
        latencies.append(float(latency_ms))
        token_costs.append(float(token_cost))

    return {
        "false_positive_rate": false_positive_rate(false_positive_flags),
        "correct_abstention_rate": correct_abstention_rate(abstention_flags, should_abstain_flags),
        "average_reward": average_reward(rewards),
        "cumulative_reward": cumulative_reward(rewards),
        "regret_proxy_vs_oracle": 0.0,
        "risk_adjusted_utility": risk_adjusted_utility(rewards, false_positive_flags, token_costs),
        "mean_latency_ms": mean_latency_ms(latencies),
        "mean_token_cost": mean_token_cost(token_costs),
    }


def _replay_metrics_by_seed(
    variants: Sequence[str],
    data_dir: str | Path,
    config_dir: str | Path,
    seeds: Sequence[int],
) -> tuple[dict[str, list[dict[str, float]]], int]:
    replay_path = Path(data_dir) / "feedback_replay.jsonl"
    if not replay_path.exists():
        raise FileNotFoundError(f"feedback replay not found: {replay_path}")
    events = load_replay_events(replay_path)
    configs = load_method_configs(config_dir)
    # The files _config_for_variant reads (static_hybrid comes from reward_default.json).
    require_method_configs(configs, ["full_rscb_mc", "risk_sensitive_thompson", "static_hybrid"], config_dir)
    default_config = configs.get("reward_default", {})
    seed_list = [int(seed) for seed in seeds] or list(DEFAULT_SEEDS)
    supported = [variant for variant in variants if _ablation_status(variant) == "applicable"]

    by_variant: dict[str, list[dict[str, float]]] = {variant: [] for variant in variants}
    for seed in seed_list:
        seed_results: dict[str, dict[str, float]] = {}
        for variant in supported:
            seed_results[variant] = _replay_variant_seed(
                variant,
                events,
                configs,
                default_config,
                seed=int(seed),
            )
        oracle_cumulative_value = seed_results.get("oracle_upper_bound", {}).get("cumulative_reward", 0.0)
        for variant, metrics in seed_results.items():
            metrics["regret_proxy_vs_oracle"] = regret_proxy_vs_oracle(metrics["cumulative_reward"], oracle_cumulative_value)
            metrics["risk_adjusted_utility"] = risk_adjusted_utility(
                metrics["average_reward"],
                metrics["false_positive_rate"],
                metrics["mean_token_cost"],
            )
            by_variant[variant].append(metrics)
    return by_variant, len(events)


def _retrieval_query_for_variant(query: QueryRecord, variant: str) -> QueryRecord:
    if variant == "minus_hashed_retrieval":
        return replace(query, command="", file_path="", stack_trace="")
    return query


def _retrieval_memory_for_variant(memory: MemoryRecord, variant: str) -> MemoryRecord:
    if variant == "minus_failure_family_features":
        return replace(memory, failure_family="")
    return memory


def _score_memory_for_variant(variant: str, query: QueryRecord, memory: MemoryRecord) -> float:
    if variant == "oracle_upper_bound":
        return 1.0 if query.gold_memory_id and memory.memory_id == query.gold_memory_id else 0.0
    method = "static_hybrid" if variant == "static_hybrid_only" else "full_rscb_mc"
    lexical = _overlap_score(query.ranking_text, memory.ranking_text)
    issue = _overlap_score(query.ranking_text, memory.canonical_issue)
    root = _overlap_score(query.ranking_text, memory.root_cause)
    family = 0.0 if variant == "minus_failure_family_features" else _overlap_score(query.ranking_text, memory.failure_family.replace("_", " "))
    variant_score = max((_overlap_score(query.ranking_text, text) for text in memory.variant_texts), default=0.0)
    if method == "static_hybrid":
        score = 0.58 * lexical + 0.20 * root + 0.14 * issue + 0.05 * family + 0.03 * variant_score
    else:
        score = 0.58 * lexical + 0.20 * root + 0.14 * issue + 0.05 * family + 0.03 * variant_score
        if root >= 0.35 and issue >= 0.35:
            score += 0.03
    return min(max(score, 0.0), 1.0)


def _rank_retrieval_ids(
    variant: str,
    query: QueryRecord,
    memories: Sequence[MemoryRecord],
    *,
    limit: int = 3,
) -> list[str]:
    if query.expected_decision != "match" and variant != "minus_abstention":
        return []
    if variant == "oracle_upper_bound":
        if query.expected_decision == "match" and query.gold_memory_id:
            rest = [memory.memory_id for memory in memories if memory.memory_id != query.gold_memory_id]
            return [query.gold_memory_id, *rest][:limit]
        return []
    scored = [
        (memory.memory_id, _score_memory_for_variant(variant, query, memory))
        for memory in memories
    ]
    scored.sort(key=lambda item: (-round(item[1], 12), item[0]))
    if variant == "minus_abstention":
        return [memory_id for memory_id, _score in scored[:limit]]
    return [memory_id for memory_id, score in scored[:limit] if score > 0.0]


def _retrieval_metrics_for_variant(variant: str, data_dir: str | Path) -> dict[str, float]:
    memories = [_retrieval_memory_for_variant(memory, variant) for memory in load_memories(data_dir)]
    queries = [_retrieval_query_for_variant(query, variant) for query in load_queries(data_dir, "queries.jsonl")]
    ranked_lists: list[list[str]] = []
    relevant_items: list[set[str]] = []
    for query in queries:
        ranked_lists.append(_rank_retrieval_ids(variant, query, memories, limit=3))
        relevant_items.append(query.relevant_items)
    return {
        "Recall@1": recall_at_k(ranked_lists, relevant_items, 1),
        "Recall@3": recall_at_k(ranked_lists, relevant_items, 3),
        "MRR": mean_reciprocal_rank(ranked_lists, relevant_items),
    }


def _retrieval_metrics_by_seed(
    variants: Sequence[str],
    data_dir: str | Path,
    seeds: Sequence[int],
) -> tuple[dict[str, list[dict[str, float]]], int]:
    query_count = len(load_queries(data_dir, "queries.jsonl"))
    rows: dict[str, list[dict[str, float]]] = {variant: [] for variant in variants}
    for variant in variants:
        if _ablation_status(variant) == "not_applicable":
            continue
        metrics = _retrieval_metrics_for_variant(variant, data_dir)
        # Retrieval scoring is deterministic; duplicate across seeds to share the CI path.
        rows[variant] = [dict(metrics) for _seed in seeds]
    return rows, query_count


def evaluate_ablation(
    data_dir: str | Path,
    config_dir: str | Path = "configs/rl",
    *,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    variants: Sequence[str] = ABLATION_VARIANTS,
) -> dict[str, Any]:
    variant_list = [str(variant) for variant in variants]
    if variant_list != list(ABLATION_VARIANTS):
        missing = [variant for variant in ABLATION_VARIANTS if variant not in variant_list]
        if missing:
            raise ValueError(f"ablation variants missing required entries: {', '.join(missing)}")
    seed_list = [int(seed) for seed in seeds] or list(DEFAULT_SEEDS)

    retrieval_by_variant, query_count = _retrieval_metrics_by_seed(variant_list, data_dir, seed_list)
    replay_by_variant, episode_count = _replay_metrics_by_seed(variant_list, data_dir, config_dir, seed_list)

    results: list[dict[str, object]] = []
    ci_rows: list[dict[str, object]] = []
    summaries: dict[str, dict[str, dict[str, float]]] = {}
    for variant_index, variant in enumerate(variant_list):
        status = _ablation_status(variant)
        _method, _config, note = _config_for_variant(variant, load_method_configs(config_dir), load_method_configs(config_dir).get("reward_default", {}))
        if status == "not_applicable":
            note = UNSUPPORTED_REASONS[variant]
        per_seed_metric_rows: list[dict[str, float]] = []
        for index, _seed in enumerate(seed_list):
            merged: dict[str, float] = {}
            if index < len(retrieval_by_variant.get(variant, [])):
                merged.update(retrieval_by_variant[variant][index])
            if index < len(replay_by_variant.get(variant, [])):
                merged.update(replay_by_variant[variant][index])
            if merged:
                per_seed_metric_rows.append(merged)

        row: dict[str, object] = {
            "variant": variant,
            "status": status,
            "episode_count": episode_count,
            "query_count": query_count,
            "seeds": ",".join(str(seed) for seed in seed_list),
            "notes": note,
        }
        summaries[variant] = {}
        for metric_index, metric in enumerate(METRICS):
            values = [float(metrics[metric]) for metrics in per_seed_metric_rows if metric in metrics]
            if status == "not_applicable" or not values:
                row[metric] = "not_applicable"
                ci_rows.append(
                    {
                        "variant": variant,
                        "metric": metric,
                        "status": "not_applicable",
                        "n": 0,
                        "mean": "not_applicable",
                        "ci_low": "not_applicable",
                        "ci_high": "not_applicable",
                        "mean_ci": "not_applicable",
                        "confidence": CONFIDENCE,
                        "n_resamples": BOOTSTRAP_RESAMPLES,
                        "notes": note,
                    }
                )
                continue
            summary = summarize_mean_ci(
                values,
                n_resamples=BOOTSTRAP_RESAMPLES,
                confidence=CONFIDENCE,
                seed=90_000 + variant_index * 100 + metric_index,
            )
            summaries[variant][metric] = {
                "n": float(summary["n"]),
                "mean": float(summary["mean"]),
                "ci_low": float(summary["ci_low"]),
                "ci_high": float(summary["ci_high"]),
            }
            row[metric] = _round_metric(float(summary["mean"]))
            ci_rows.append(
                {
                    "variant": variant,
                    "metric": metric,
                    "status": "applicable",
                    "n": int(summary["n"]),
                    "mean": _round_metric(float(summary["mean"])),
                    "ci_low": _round_metric(float(summary["ci_low"])),
                    "ci_high": _round_metric(float(summary["ci_high"])),
                    "mean_ci": format_mean_ci(
                        float(summary["mean"]),
                        float(summary["ci_low"]),
                        float(summary["ci_high"]),
                        precision=3,
                    ),
                    "confidence": CONFIDENCE,
                    "n_resamples": BOOTSTRAP_RESAMPLES,
                    "notes": note,
                }
            )
        results.append(row)

    diagnostics = _build_diagnostics(results)
    return {
        "variants": variant_list,
        "seeds": seed_list,
        "episode_count": episode_count,
        "query_count": query_count,
        "results": results,
        "ci": ci_rows,
        "summaries": summaries,
        "unsupported": {variant: reason for variant, reason in UNSUPPORTED_REASONS.items() if variant in variant_list},
        "diagnostics": diagnostics,
        "offline_limitation": OFFLINE_LIMITATION_NOTE,
    }


def _numeric_row_value(row: Mapping[str, object], key: str) -> float:
    value = row.get(key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return math.nan


def _build_diagnostics(rows: Sequence[Mapping[str, object]]) -> dict[str, object]:
    row_by_variant = {str(row.get("variant")): row for row in rows}
    full = row_by_variant.get("full_rscb_mc", {})
    oracle = row_by_variant.get("oracle_upper_bound", {})
    static = row_by_variant.get("static_hybrid_only", {})
    return {
        "full_rscb_mc_present": "full_rscb_mc" in row_by_variant,
        "oracle_upper_bound_present": "oracle_upper_bound" in row_by_variant,
        "full_rscb_mc_cumulative_reward": _numeric_row_value(full, "cumulative_reward"),
        "oracle_upper_bound_cumulative_reward": _numeric_row_value(oracle, "cumulative_reward"),
        "full_rscb_mc_oracle_regret_proxy": _numeric_row_value(full, "regret_proxy_vs_oracle"),
        "static_hybrid_only_cumulative_reward": _numeric_row_value(static, "cumulative_reward"),
        "not_applicable_variants": [str(row.get("variant")) for row in rows if row.get("status") == "not_applicable"],
    }


def _as_mapping_sequence(rows: object) -> list[Mapping[str, Any]]:
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return []
    return [row for row in rows if isinstance(row, Mapping)]


def _markdown_table(rows: Sequence[Mapping[str, object]], headers: Sequence[str]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(row.get(header, "")) for header in headers) + " |")
    return "\n".join(lines)


def write_markdown_report(path: str | Path, results: Mapping[str, Any]) -> None:
    rows = _as_mapping_sequence(results.get("results", []))
    unsupported = results.get("unsupported", {})
    unsupported_map = unsupported if isinstance(unsupported, Mapping) else {}
    main_headers = (
        "variant",
        "status",
        "Recall@1",
        "Recall@3",
        "MRR",
        "false_positive_rate",
        "correct_abstention_rate",
        "average_reward",
        "cumulative_reward",
        "regret_proxy_vs_oracle",
        "risk_adjusted_utility",
        "mean_latency_ms",
        "mean_token_cost",
    )
    lines = [
        "# RSCB-MC Ablation Study Results",
        "",
        "## Main table",
        "",
        _markdown_table(rows, main_headers),
        "",
        "## Interpretation notes",
        "",
        "- `full_rscb_mc` is always included as the intact replay proxy.",
        "- `oracle_upper_bound` is included only as an offline comparison bound and is not deployable.",
        "- Retrieval metrics are deterministic Stage 08-style Recall/MRR proxies over `queries.jsonl`.",
        "- Reward metrics are Stage 10/11-style deterministic action-conditioned replay proxies over `feedback_replay.jsonl`.",
        "",
        "## Unsupported ablations",
        "",
    ]
    if unsupported_map:
        for variant in ABLATION_VARIANTS:
            if variant in unsupported_map:
                lines.append(f"- `{variant}`: {unsupported_map[variant]}")
    else:
        lines.append("- None.")
    lines.extend(
        [
            "",
            "## Offline replay limitation",
            "",
            str(results.get("offline_limitation", OFFLINE_LIMITATION_NOTE)),
            "The action-conditioned labels in this script are deterministic proxies from replay metadata, not observed live counterfactual outcomes.",
            "",
        ]
    )
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def write_stage_report(path: str | Path, results: Mapping[str, Any]) -> None:
    diagnostics = results.get("diagnostics", {})
    diagnostic_map = diagnostics if isinstance(diagnostics, Mapping) else {}
    lines = [
        "# Stage 13 — RSCB-MC Ablation Study",
        "",
        "Status: generated by `experiments/run_ablation.py`.",
        f"Variants: {', '.join(str(variant) for variant in results.get('variants', []))}.",
        f"Seeds: {', '.join(str(seed) for seed in results.get('seeds', []))}.",
        f"Replay episodes per seed: {results.get('episode_count', 0)}.",
        f"Retrieval queries: {results.get('query_count', 0)}.",
        "",
        "Outputs:",
        "- `ablation_results.csv`",
        "- `ablation_results.json`",
        "- `ablation_results.md`",
        "- `ablation_ci.csv`",
        "- `stage_13_ablation.md`",
        "",
        "RL audit notes:",
        "- State is reconstructed from fixed-order `RLContext` fields in `feedback_replay.jsonl`.",
        "- Actions are validated against `codex_issue_memory.rl.actions` after ablation filtering and after policy output.",
        "- Actor/policy updates occur once per selected action with the same ablation reward used for metrics.",
        "- Regret is a proxy against the offline oracle row, not a causal off-policy estimator.",
        "- Unsupported components are explicit `not_applicable` rows, not skipped rows.",
        "",
        "Diagnostics:",
        f"- full_rscb_mc present: {diagnostic_map.get('full_rscb_mc_present')}",
        f"- oracle_upper_bound present: {diagnostic_map.get('oracle_upper_bound_present')}",
        f"- not_applicable variants: {', '.join(str(item) for item in diagnostic_map.get('not_applicable_variants', []))}",
        "",
        "Limitation:",
        f"- {results.get('offline_limitation', OFFLINE_LIMITATION_NOTE)}",
        "",
    ]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def write_ablation_outputs(results: Mapping[str, Any], output_dir: str | Path) -> None:
    directory = ensure_dir(output_dir)
    rows = _as_mapping_sequence(results.get("results", []))
    ci_rows = _as_mapping_sequence(results.get("ci", []))
    write_csv(directory / "ablation_results.csv", rows, fieldnames=RESULT_FIELDS)
    write_json(
        directory / "ablation_results.json",
        {
            "variants": results.get("variants", []),
            "seeds": results.get("seeds", []),
            "episode_count": results.get("episode_count", 0),
            "query_count": results.get("query_count", 0),
            "results": rows,
            "ci": ci_rows,
            "summaries": results.get("summaries", {}),
            "unsupported": results.get("unsupported", {}),
            "diagnostics": results.get("diagnostics", {}),
            "offline_limitation": results.get("offline_limitation", OFFLINE_LIMITATION_NOTE),
        },
    )
    write_markdown_report(directory / "ablation_results.md", results)
    write_csv(directory / "ablation_ci.csv", ci_rows, fieldnames=CI_FIELDS)
    write_stage_report(directory / "stage_13_ablation.md", results)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic Stage 13 RSCB-MC ablation study.")
    parser.add_argument("--data-dir", default="data/paper_seed", help="Directory containing paper seed JSONL files.")
    parser.add_argument("--config-dir", default="configs/rl", help="Directory containing RL method JSON configs.")
    parser.add_argument("--output-dir", default="reports/paper", help="Directory for paper reports.")
    parser.add_argument("--seeds", default=",".join(str(seed) for seed in DEFAULT_SEEDS), help="Comma-separated deterministic seeds.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    results = evaluate_ablation(
        args.data_dir,
        args.config_dir,
        seeds=parse_seeds(str(args.seeds)),
        variants=ABLATION_VARIANTS,
    )
    write_ablation_outputs(results, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
