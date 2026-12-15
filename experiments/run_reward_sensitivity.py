#!/usr/bin/env python3
"""Reward-sensitivity sweep for RSCB-MC paper replay.

This script measures how false-positive penalty and reward design choices affect
``risk_sensitive_thompson`` and ``full_rscb_mc`` on the deterministic paper
``feedback_replay.jsonl``.  It uses local replay metadata only, performs no
network or LLM calls, and preserves the package/import root
``codex_issue_memory``.

The replay label is the Stage 10 deterministic action-conditioned proxy: when a
policy selects an action that differs from the logged action, metadata such as
``expected_decision`` and ``is_false_positive`` is used to derive a local feedback
label.  This is useful for reward-sensitivity stress testing, but it is not a
causal counterfactual estimate of live deployment.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for candidate in (ROOT, SRC):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from codex_issue_memory.evaluation.io import ensure_dir, write_csv, write_json  # noqa: E402
from codex_issue_memory.evaluation.metrics import (  # noqa: E402
    abstention_rate,
    average_reward,
    correct_abstention_rate,
    cumulative_reward,
    false_positive_rate,
    mean_token_cost,
    risk_adjusted_utility,
    verified_reuse_rate,
)
from codex_issue_memory.evaluation.statistics import format_mean_ci, summarize_mean_ci  # noqa: E402
from codex_issue_memory.rl.actions import get_action_metadata, validate_action  # noqa: E402
from codex_issue_memory.rl.off_policy_eval import OFFLINE_LIMITATION_NOTE  # noqa: E402
from codex_issue_memory.rl.replay import load_replay_events  # noqa: E402
from codex_issue_memory.rl.types import RewardComponents, RewardConfig, RLContext  # noqa: E402
from experiments.run_algorithm_comparison import (  # noqa: E402
    ReplayPolicy,
    _event_mapping,
    _latency_for_action,
    _select_action,
    _token_cost_for_action,
    _validated_actions,
    build_experiment_policy,
    derive_feedback_type,
    load_method_configs,
    parse_seeds,
    require_method_configs,
)

POLICIES: tuple[str, ...] = ("risk_sensitive_thompson", "full_rscb_mc")
FALSE_POSITIVE_PENALTIES: tuple[float, ...] = (-1.0, -2.5, -4.0, -8.0)
ACCEPTED_REWARDS: tuple[float, ...] = (0.25, 0.5, 1.0)
CORRECT_ABSTAIN_REWARDS: tuple[float, ...] = (0.1, 0.3, 0.5)
TOKEN_PENALTIES: tuple[float, ...] = (0.0, 0.01, 0.05)
DEFAULT_SEEDS: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9)
CONFIDENCE = 0.95
BOOTSTRAP_RESAMPLES = 1000

METRICS: tuple[str, ...] = (
    "average_reward",
    "cumulative_reward",
    "false_positive_rate",
    "verified_reuse_rate",
    "abstention_rate",
    "correct_abstention_rate",
    "mean_token_cost",
    "risk_adjusted_utility",
)

RESULT_FIELDS: tuple[str, ...] = (
    "config_id",
    "policy_name",
    "seeds",
    "episode_count",
    "false_positive_penalty",
    "accepted_reward",
    "correct_abstain_reward",
    "token_penalty",
    *METRICS,
    "notes",
)

BY_SEED_FIELDS: tuple[str, ...] = (
    "config_id",
    "policy_name",
    "seed",
    "episode_count",
    "false_positive_penalty",
    "accepted_reward",
    "correct_abstain_reward",
    "token_penalty",
    *METRICS,
)

TREND_FIELDS: tuple[str, ...] = (
    "false_positive_penalty",
    "average_reward",
    "cumulative_reward",
    "false_positive_rate",
    "abstention_rate",
    "risk_adjusted_utility",
)


@dataclass(frozen=True, slots=True)
class RewardDesign:
    """One reward-design point in the Stage 12 sensitivity grid."""

    config_id: str
    false_positive_penalty: float
    accepted_reward: float
    correct_abstain_reward: float
    token_penalty: float
    verified_fix_reward: float = 2.0
    rejected_penalty: float = -1.0
    latency_penalty: float = 0.001

    def to_reward_config(self) -> RewardConfig:
        """Return a typed config carrier without invoking default validation.

        Some requested stress-test points intentionally violate the default
        conservative constraint ``gamma > alpha > beta`` (for example gamma=1.0
        with alpha=2.0).  Stage 12 keeps those points to expose reward-design
        sensitivity, while documenting that limitation in the reports.
        """

        return RewardConfig(
            alpha=float(self.verified_fix_reward),
            beta=float(self.accepted_reward),
            kappa=float(self.correct_abstain_reward),
            gamma=abs(float(self.false_positive_penalty)),
            delta=abs(float(self.rejected_penalty)),
            eta=float(self.latency_penalty),
            lambda_token=float(self.token_penalty),
        )

    def row_fields(self) -> dict[str, object]:
        return {
            "config_id": self.config_id,
            "false_positive_penalty": _round_metric(self.false_positive_penalty),
            "accepted_reward": _round_metric(self.accepted_reward),
            "correct_abstain_reward": _round_metric(self.correct_abstain_reward),
            "token_penalty": _round_metric(self.token_penalty),
        }


@dataclass(frozen=True, slots=True)
class RewardSensitivityEpisode:
    event_id: str
    policy_name: str
    seed: int
    selected_action: str
    derived_feedback_type: str
    expected_decision: str
    token_cost: float
    total_reward: float
    is_verified_fix: bool
    is_false_positive: bool
    is_abstention: bool
    is_correct_abstention: bool


def _safe_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float, str)):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _round_metric(value: float) -> float:
    return round(float(value), 6)


def _mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return math.fsum(float(value) for value in values) / float(len(values))


def reward_design_grid() -> list[RewardDesign]:
    """Return the deterministic 4×3×3×3 requested reward grid."""

    designs: list[RewardDesign] = []
    for fp_penalty in FALSE_POSITIVE_PENALTIES:
        for accepted in ACCEPTED_REWARDS:
            for correct_abstain in CORRECT_ABSTAIN_REWARDS:
                for token_penalty in TOKEN_PENALTIES:
                    config_id = (
                        f"fp{abs(fp_penalty):g}_acc{accepted:g}_"
                        f"cab{correct_abstain:g}_tok{token_penalty:g}"
                    ).replace(".", "p")
                    designs.append(
                        RewardDesign(
                            config_id=config_id,
                            false_positive_penalty=fp_penalty,
                            accepted_reward=accepted,
                            correct_abstain_reward=correct_abstain,
                            token_penalty=token_penalty,
                        )
                    )
    return designs


def _context_from_event(event: Mapping[str, Any]) -> RLContext:
    context = event.get("context")
    if isinstance(context, RLContext):
        return context
    context_features = event.get("context_features")
    if isinstance(context_features, Mapping):
        return RLContext.from_dict(context_features)
    return RLContext.from_dict({})


def _actions_from_event(event: Mapping[str, Any]) -> list[str]:
    raw_actions = event.get("available_actions", [])
    if not isinstance(raw_actions, Sequence) or isinstance(raw_actions, (str, bytes)):
        raw_actions = []
    return _validated_actions([str(action) for action in raw_actions])


def _expected_decision(event: Mapping[str, Any]) -> str:
    metadata = _event_mapping(event)
    expected = str(metadata.get("expected_decision", event.get("expected_decision", "")))
    if expected:
        return expected
    return "abstain" if str(event.get("feedback_type", "")) == "correct_abstain" else "match"


def compute_sensitivity_reward(
    feedback_type: str,
    *,
    latency_cost: float,
    token_cost: float,
    design: RewardDesign,
) -> RewardComponents:
    """Compute reward using the Stage 12 design even for stress-test weights."""

    verified_fix_flag = feedback_type == "fix_verified"
    accepted_flag = feedback_type in {"fix_verified", "candidate_accepted"}
    correct_abstain_flag = feedback_type == "correct_abstain"
    false_positive_flag = feedback_type == "false_positive"
    rejected_flag = feedback_type in {"candidate_rejected", "wrong_abstain"}

    verified_fix_reward = float(design.verified_fix_reward) if verified_fix_flag else 0.0
    accepted_reward_value = float(design.accepted_reward) if accepted_flag else 0.0
    correct_abstain_reward_value = float(design.correct_abstain_reward) if correct_abstain_flag else 0.0
    false_positive_penalty_value = float(design.false_positive_penalty) if false_positive_flag else 0.0
    rejected_penalty_value = float(design.rejected_penalty) if rejected_flag else 0.0
    latency_penalty_value = -float(design.latency_penalty) * max(float(latency_cost), 0.0)
    token_penalty_value = -float(design.token_penalty) * max(float(token_cost), 0.0)
    total_reward = (
        verified_fix_reward
        + accepted_reward_value
        + correct_abstain_reward_value
        + false_positive_penalty_value
        + rejected_penalty_value
        + latency_penalty_value
        + token_penalty_value
    )
    return RewardComponents(
        verified_fix_reward=verified_fix_reward,
        accepted_reward=accepted_reward_value,
        correct_abstain_reward=correct_abstain_reward_value,
        false_positive_penalty=false_positive_penalty_value,
        rejected_penalty=rejected_penalty_value,
        latency_penalty=latency_penalty_value,
        token_penalty=token_penalty_value,
        total_reward=total_reward,
    )


def _policy_for_design(
    policy_name: str,
    configs: Mapping[str, Mapping[str, Any]],
    default_config: Mapping[str, Any],
    seed: int,
) -> ReplayPolicy:
    config = configs.get(policy_name, default_config)
    return build_experiment_policy(policy_name, config, seed)


def replay_reward_sensitivity_policy(
    policy_name: str,
    events: Sequence[Mapping[str, Any]],
    configs: Mapping[str, Mapping[str, Any]],
    default_config: Mapping[str, Any],
    *,
    seed: int,
    design: RewardDesign,
) -> dict[str, Any]:
    """Replay one policy/seed/design and return deterministic metrics."""

    policy = _policy_for_design(policy_name, configs, default_config, int(seed))
    if hasattr(policy, "reset"):
        policy.reset(int(seed))

    episodes: list[RewardSensitivityEpisode] = []
    for index, event in enumerate(events):
        context = _context_from_event(event)
        actions = _actions_from_event(event)
        metadata = dict(_event_mapping(event))
        decision = _select_action(policy, context, actions, metadata)
        selected_action = decision.action_key
        validate_action(selected_action)
        derived_feedback = derive_feedback_type(selected_action, event)
        latency_ms = _latency_for_action(selected_action, event)
        token_cost = _token_cost_for_action(selected_action, event)
        reward = compute_sensitivity_reward(
            derived_feedback,
            latency_cost=latency_ms,
            token_cost=token_cost,
            design=design,
        )
        policy.update(decision, reward)

        action_metadata = get_action_metadata(selected_action)
        is_abstention = bool(action_metadata.get("is_abstention"))
        episodes.append(
            RewardSensitivityEpisode(
                event_id=str(event.get("event_id", f"event_{index:05d}")),
                policy_name=policy_name,
                seed=int(seed),
                selected_action=selected_action,
                derived_feedback_type=derived_feedback,
                expected_decision=_expected_decision(event),
                token_cost=token_cost,
                total_reward=float(reward.total_reward),
                is_verified_fix=derived_feedback == "fix_verified",
                is_false_positive=derived_feedback == "false_positive",
                is_abstention=is_abstention,
                is_correct_abstention=is_abstention and derived_feedback == "correct_abstain",
            )
        )

    metrics = compute_reward_sensitivity_metrics(episodes)
    return {
        "config_id": design.config_id,
        "policy_name": policy_name,
        "seed": int(seed),
        "episode_count": len(episodes),
        "reward_design": design.row_fields(),
        "metrics": metrics,
        "policy_state": policy.to_dict(),
    }


def compute_reward_sensitivity_metrics(episodes: Sequence[RewardSensitivityEpisode]) -> dict[str, float]:
    rewards = [episode.total_reward for episode in episodes]
    false_positive_flags = [episode.is_false_positive for episode in episodes]
    verified_flags = [episode.is_verified_fix for episode in episodes]
    abstention_flags = [episode.is_abstention for episode in episodes]
    should_abstain_flags = [episode.expected_decision == "abstain" for episode in episodes]
    token_costs = [episode.token_cost for episode in episodes]
    metrics = {
        "average_reward": average_reward(rewards),
        "cumulative_reward": cumulative_reward(rewards),
        "false_positive_rate": false_positive_rate(false_positive_flags),
        "verified_reuse_rate": verified_reuse_rate(verified_flags),
        "abstention_rate": abstention_rate(abstention_flags),
        "correct_abstention_rate": correct_abstention_rate(abstention_flags, should_abstain_flags),
        "mean_token_cost": mean_token_cost(token_costs),
    }
    metrics["risk_adjusted_utility"] = risk_adjusted_utility(
        metrics["average_reward"],
        metrics["false_positive_rate"],
        metrics["mean_token_cost"],
    )
    return {metric: float(metrics[metric]) for metric in METRICS}


def _aggregate_runs(runs: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    aggregated: dict[str, float] = {}
    for metric in METRICS:
        values = [
            _safe_float(run.get("metrics", {}).get(metric))
            for run in runs
            if isinstance(run.get("metrics"), Mapping)
        ]
        aggregated[metric] = _mean(values)
    return aggregated


def _build_by_seed_rows(runs: Sequence[Mapping[str, Any]], designs_by_id: Mapping[str, RewardDesign]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for run in runs:
        design = designs_by_id[str(run.get("config_id", ""))]
        metrics = run.get("metrics") if isinstance(run.get("metrics"), Mapping) else {}
        row: dict[str, object] = {
            **design.row_fields(),
            "policy_name": str(run.get("policy_name", "")),
            "seed": int(_safe_float(run.get("seed"))),
            "episode_count": int(_safe_float(run.get("episode_count"))),
        }
        for metric in METRICS:
            row[metric] = _round_metric(_safe_float(metrics.get(metric) if isinstance(metrics, Mapping) else None))
        rows.append(row)
    return rows


def _build_result_rows(
    runs_by_config_policy: Mapping[tuple[str, str], Sequence[Mapping[str, Any]]],
    designs_by_id: Mapping[str, RewardDesign],
    seeds: Sequence[int],
) -> list[dict[str, object]]:
    seed_label = ",".join(str(seed) for seed in seeds)
    rows: list[dict[str, object]] = []
    for config_id in sorted(designs_by_id):
        design = designs_by_id[config_id]
        for policy_name in POLICIES:
            runs = runs_by_config_policy.get((config_id, policy_name), [])
            metrics = _aggregate_runs(runs)
            row: dict[str, object] = {
                **design.row_fields(),
                "policy_name": policy_name,
                "seeds": seed_label,
                "episode_count": int(_safe_float(runs[0].get("episode_count"))) if runs else 0,
                "notes": "mean over deterministic seeds; action-conditioned offline replay proxy",
            }
            for metric in METRICS:
                row[metric] = _round_metric(metrics[metric])
            rows.append(row)
    return rows


def _build_trend_rows(result_rows: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    grouped: dict[float, list[Mapping[str, object]]] = defaultdict(list)
    for row in result_rows:
        grouped[_safe_float(row.get("false_positive_penalty"))].append(row)
    trend_rows: list[dict[str, object]] = []
    for penalty in sorted(grouped, reverse=True):
        rows = grouped[penalty]
        trend_row: dict[str, object] = {"false_positive_penalty": _round_metric(penalty)}
        for metric in TREND_FIELDS[1:]:
            trend_row[metric] = _round_metric(_mean([_safe_float(row.get(metric)) for row in rows]))
        trend_rows.append(trend_row)
    return trend_rows


def _build_ci_summary(result_rows: Sequence[Mapping[str, object]]) -> dict[str, dict[str, object]]:
    summaries: dict[str, dict[str, object]] = {}
    for metric_index, metric in enumerate(METRICS):
        values = [_safe_float(row.get(metric)) for row in result_rows]
        summary = summarize_mean_ci(
            values,
            n_resamples=BOOTSTRAP_RESAMPLES,
            confidence=CONFIDENCE,
            seed=90_000 + metric_index,
        )
        summaries[metric] = {
            **summary,
            "mean_ci": format_mean_ci(
                float(summary["mean"]),
                float(summary["ci_low"]),
                float(summary["ci_high"]),
                precision=3,
            ),
        }
    return summaries


def _best_row(result_rows: Sequence[Mapping[str, object]]) -> dict[str, object]:
    if not result_rows:
        return {}
    return dict(
        max(
            result_rows,
            key=lambda row: (
                _safe_float(row.get("risk_adjusted_utility")),
                _safe_float(row.get("average_reward")),
                -_safe_float(row.get("false_positive_rate")),
            ),
        )
    )


def _lowest_fp_row(result_rows: Sequence[Mapping[str, object]]) -> dict[str, object]:
    if not result_rows:
        return {}
    return dict(
        min(
            result_rows,
            key=lambda row: (
                _safe_float(row.get("false_positive_rate")),
                -_safe_float(row.get("risk_adjusted_utility")),
            ),
        )
    )


def _format_row_config(row: Mapping[str, object]) -> str:
    return (
        f"{row.get('policy_name', '')} / {row.get('config_id', '')} "
        f"(fp={row.get('false_positive_penalty', '')}, "
        f"accepted={row.get('accepted_reward', '')}, "
        f"correct_abstain={row.get('correct_abstain_reward', '')}, "
        f"token={row.get('token_penalty', '')})"
    )


def evaluate_reward_sensitivity(
    data_dir: str | Path,
    config_dir: str | Path = "configs/rl",
    *,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    policies: Sequence[str] = POLICIES,
) -> dict[str, Any]:
    """Run the requested reward grid over the selected RSCB-MC policies."""

    replay_path = Path(data_dir) / "feedback_replay.jsonl"
    if not replay_path.exists():
        raise FileNotFoundError(f"feedback replay not found: {replay_path}")
    events = load_replay_events(replay_path)
    configs = load_method_configs(config_dir)
    default_config = configs.get("reward_default", {})
    seed_list = [int(seed) for seed in seeds] or list(DEFAULT_SEEDS)
    policy_list = [str(policy) for policy in policies]
    unsupported = sorted(set(policy_list) - set(POLICIES))
    if unsupported:
        raise ValueError(f"Unsupported Stage 12 policies: {', '.join(unsupported)}")
    require_method_configs(configs, policy_list, config_dir)

    designs = reward_design_grid()
    designs_by_id = {design.config_id: design for design in designs}
    runs: list[dict[str, Any]] = []
    runs_by_config_policy: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for design in designs:
        for policy_name in policy_list:
            for seed in seed_list:
                run = replay_reward_sensitivity_policy(
                    policy_name,
                    events,
                    configs,
                    default_config,
                    seed=int(seed),
                    design=design,
                )
                runs.append(run)
                runs_by_config_policy[(design.config_id, policy_name)].append(run)

    result_rows = _build_result_rows(runs_by_config_policy, designs_by_id, seed_list)
    by_seed_rows = _build_by_seed_rows(runs, designs_by_id)
    trend_rows = _build_trend_rows(result_rows)
    best = _best_row(result_rows)
    lowest_fp = _lowest_fp_row(result_rows)
    diagnostics = {
        "best_config": best,
        "lowest_false_positive_config": lowest_fp,
        "fp_penalty_trend": trend_rows,
        "metric_ci_over_grid": _build_ci_summary(result_rows),
        "reward_design_limitation": (
            "Current policy updates consume categorical reward signs/components; "
            "therefore reward magnitude changes alter reported utility directly, "
            "but may not alter action selection unless they change component signs."
        ),
    }
    return {
        "policies": policy_list,
        "seeds": seed_list,
        "episode_count": len(events),
        "sweep": {
            "false_positive_penalty": list(FALSE_POSITIVE_PENALTIES),
            "accepted_reward": list(ACCEPTED_REWARDS),
            "correct_abstain_reward": list(CORRECT_ABSTAIN_REWARDS),
            "token_penalty": list(TOKEN_PENALTIES),
            "config_count": len(designs),
        },
        "results": result_rows,
        "by_seed": by_seed_rows,
        "fp_penalty_trend": trend_rows,
        "diagnostics": diagnostics,
        "offline_limitation": OFFLINE_LIMITATION_NOTE,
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


def write_reward_sensitivity_outputs(results: Mapping[str, Any], output_dir: str | Path) -> None:
    """Write Stage 12 CSV, JSON, Markdown, and stage report artifacts."""

    directory = ensure_dir(output_dir)
    result_rows = _as_mapping_sequence(results.get("results", []))
    by_seed_rows = _as_mapping_sequence(results.get("by_seed", []))
    trend_rows = _as_mapping_sequence(results.get("fp_penalty_trend", []))
    write_csv(directory / "reward_sensitivity.csv", result_rows, fieldnames=RESULT_FIELDS)
    write_json(
        directory / "reward_sensitivity.json",
        {
            "policies": results.get("policies", []),
            "seeds": results.get("seeds", []),
            "episode_count": results.get("episode_count", 0),
            "sweep": results.get("sweep", {}),
            "results": result_rows,
            "by_seed": by_seed_rows,
            "fp_penalty_trend": trend_rows,
            "diagnostics": results.get("diagnostics", {}),
            "offline_limitation": results.get("offline_limitation", OFFLINE_LIMITATION_NOTE),
        },
    )
    write_markdown_report(directory / "reward_sensitivity.md", results)
    write_stage_report(directory / "stage_12_reward_sensitivity.md", results)


def write_markdown_report(path: str | Path, results: Mapping[str, Any]) -> None:
    diagnostics = results.get("diagnostics", {})
    diagnostic_map = diagnostics if isinstance(diagnostics, Mapping) else {}
    best = diagnostic_map.get("best_config") if isinstance(diagnostic_map.get("best_config"), Mapping) else {}
    lowest_fp = (
        diagnostic_map.get("lowest_false_positive_config")
        if isinstance(diagnostic_map.get("lowest_false_positive_config"), Mapping)
        else {}
    )
    trend_rows = _as_mapping_sequence(results.get("fp_penalty_trend", []))
    result_rows = _as_mapping_sequence(results.get("results", []))
    top_rows = sorted(
        result_rows,
        key=lambda row: _safe_float(row.get("risk_adjusted_utility")),
        reverse=True,
    )[:8]
    main_headers = (
        "policy_name",
        "config_id",
        "average_reward",
        "false_positive_rate",
        "abstention_rate",
        "mean_token_cost",
        "risk_adjusted_utility",
    )
    trend_headers = TREND_FIELDS
    best_utility = _round_metric(_safe_float(best.get("risk_adjusted_utility") if isinstance(best, Mapping) else None))
    lowest_fp_rate = _round_metric(_safe_float(lowest_fp.get("false_positive_rate") if isinstance(lowest_fp, Mapping) else None))
    lines = [
        "# Reward Sensitivity Results",
        "",
        "## Best config",
        "",
        f"Best risk-adjusted utility: `{_format_row_config(best if isinstance(best, Mapping) else {})}` with utility `{best_utility}`.",
        "",
        "Top configurations by risk-adjusted utility:",
        "",
        _markdown_table(top_rows, main_headers),
        "",
        "## FP penalty trend",
        "",
        _markdown_table(trend_rows, trend_headers),
        "",
        "More negative false-positive penalties reduce reported reward for unsafe reuse events. In this replay, "
        "false-positive rates are primarily policy/trajectory properties; reward magnitudes mostly shift utility unless "
        "they change categorical reward signs.",
        "",
        "## Safety/performance trade-off",
        "",
        f"Lowest false-positive configuration: `{_format_row_config(lowest_fp if isinstance(lowest_fp, Mapping) else {})}` "
        f"with false-positive rate `{lowest_fp_rate}`.",
        "Higher accepted and abstention rewards can improve average reward, while larger token penalties and false-positive "
        "penalties lower reward for costly or unsafe actions. Risk-adjusted utility applies the requested safety adjustment: "
        "`average_reward - 2.0 * false_positive_rate - 0.1 * mean_token_cost`.",
        "",
        "## Reward design limitation",
        "",
        str(
            diagnostic_map.get(
                "reward_design_limitation",
                "Reward magnitudes are evaluated as offline utility, not validated as causal deployment effects.",
            )
        ),
        "Some requested stress-test points do not satisfy the default conservative reward constraint `gamma > alpha > beta`; "
        "they are retained to make sensitivity to weaker false-positive penalties visible.",
        "",
        "## Offline replay limitation",
        "",
        str(results.get("offline_limitation", OFFLINE_LIMITATION_NOTE)),
        "",
    ]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def write_stage_report(path: str | Path, results: Mapping[str, Any]) -> None:
    sweep = results.get("sweep", {}) if isinstance(results.get("sweep"), Mapping) else {}
    diagnostics = results.get("diagnostics", {}) if isinstance(results.get("diagnostics"), Mapping) else {}
    best = diagnostics.get("best_config") if isinstance(diagnostics.get("best_config"), Mapping) else {}
    lines = [
        "# Stage 12 — Reward Sensitivity",
        "",
        "Status: generated by `experiments/run_reward_sensitivity.py`.",
        f"Policies: {', '.join(str(policy) for policy in results.get('policies', []))}.",
        f"Seeds: {', '.join(str(seed) for seed in results.get('seeds', []))}.",
        f"Replay episodes per policy/seed/config: {results.get('episode_count', 0)}.",
        f"Reward configurations swept: {sweep.get('config_count', 0)}.",
        "",
        "Outputs:",
        "- `reward_sensitivity.csv`",
        "- `reward_sensitivity.json`",
        "- `reward_sensitivity.md`",
        "- `stage_12_reward_sensitivity.md`",
        "",
        "Sweep axes:",
        f"- `false_positive_penalty`: {sweep.get('false_positive_penalty', [])}",
        f"- `accepted_reward`: {sweep.get('accepted_reward', [])}",
        f"- `correct_abstain_reward`: {sweep.get('correct_abstain_reward', [])}",
        f"- `token_penalty`: {sweep.get('token_penalty', [])}",
        "",
        "Best config:",
        f"- {_format_row_config(best if isinstance(best, Mapping) else {})}",
        f"- risk_adjusted_utility: {_round_metric(_safe_float(best.get('risk_adjusted_utility') if isinstance(best, Mapping) else None))}",
        "",
        "RL audit notes:",
        "- State is reconstructed as `RLContext` from `feedback_replay.context_features`.",
        "- Actions are validated before and after policy selection.",
        "- Actor/policy updates happen once per selected action using the same reward decomposition used for metrics.",
        "- `full_rscb_mc` remains the existing risk-sensitive RSCB-MC mapping; package root stays `codex_issue_memory`.",
        "- Risk-adjusted utility uses `average_reward - 2.0 * false_positive_rate - 0.1 * mean_token_cost`.",
        "",
        "Limitation:",
        f"- {results.get('offline_limitation', OFFLINE_LIMITATION_NOTE)}",
        f"- {diagnostics.get('reward_design_limitation', '')}",
        "",
    ]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic RSCB-MC reward-sensitivity sweep.")
    parser.add_argument("--data-dir", default="data/paper_seed", help="Directory containing feedback_replay.jsonl.")
    parser.add_argument("--config-dir", default="configs/rl", help="Directory containing RL method JSON configs.")
    parser.add_argument("--output-dir", default="reports/paper", help="Directory for paper reports.")
    parser.add_argument(
        "--seeds",
        default=",".join(str(seed) for seed in DEFAULT_SEEDS),
        help="Comma-separated deterministic seeds.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    results = evaluate_reward_sensitivity(
        args.data_dir,
        args.config_dir,
        seeds=parse_seeds(str(args.seeds)),
        policies=POLICIES,
    )
    write_reward_sensitivity_outputs(results, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
