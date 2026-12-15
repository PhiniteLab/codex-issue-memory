#!/usr/bin/env python3
"""Deterministic bandit replay learning-curve experiment for paper reports.

This script replays the Stage 06/10 memory-control policies over
``feedback_replay.jsonl`` and writes per-episode learning curves.  It performs
no network or LLM calls and preserves the package/import root
``codex_issue_memory``.

The reward label is the Stage 10 deterministic action-conditioned replay proxy:
for actions that differ from the logged action, metadata such as
``expected_decision``, ``is_false_positive``, and ``is_verified_fix`` is used to
derive a local feedback label.  This is useful for reproducible learning-curve
analysis, but it is not a causal counterfactual estimate of live deployment.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for path in (ROOT, SRC):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from codex_issue_memory.evaluation.io import ensure_dir, write_csv, write_json  # noqa: E402
from codex_issue_memory.evaluation.metrics import regret_proxy_vs_oracle  # noqa: E402
from codex_issue_memory.evaluation.statistics import (  # noqa: E402
    format_mean_ci,
    summarize_mean_ci,
)
from codex_issue_memory.rl.actions import get_action_metadata, validate_action  # noqa: E402
from codex_issue_memory.rl.off_policy_eval import OFFLINE_LIMITATION_NOTE  # noqa: E402
from codex_issue_memory.rl.replay import load_replay_events  # noqa: E402
from codex_issue_memory.rl.rewards import compute_reward, load_reward_config  # noqa: E402
from codex_issue_memory.rl.types import RewardConfig, RLContext  # noqa: E402
from experiments.run_algorithm_comparison import (  # noqa: E402
    ReplayPolicy,
    _event_mapping,
    _latency_for_action,
    _round_metric,
    _select_action,
    _token_cost_for_action,
    _validated_actions,
    build_experiment_policy,
    derive_feedback_type,
    load_json_config,
    load_method_configs,
    parse_seeds,
    require_method_configs,
    reward_config_from_method_config,
)

BANDIT_POLICIES: tuple[str, ...] = (
    "epsilon_greedy",
    "ucb1",
    "thompson",
    "linucb",
    "risk_sensitive_thompson",
    "full_rscb_mc",
    "oracle_upper_bound",
)

LEARNING_CURVE_FIELDS: tuple[str, ...] = (
    "episode_index",
    "seed",
    "policy_name",
    "selected_action",
    "reward",
    "cumulative_reward",
    "rolling_average_reward",
    "false_positive_seen",
    "cumulative_false_positive_rate",
    "abstain_selected",
    "cumulative_abstention_rate",
    "verified_fix_seen",
    "cumulative_verified_reuse_rate",
    "regret_proxy_vs_oracle",
)

RESULT_FIELDS: tuple[str, ...] = (
    "policy_name",
    "seeds",
    "episode_count",
    "average_reward",
    "cumulative_reward",
    "false_positive_rate",
    "abstention_rate",
    "verified_reuse_rate",
    "regret_proxy_vs_oracle",
    "false_positive_adaptation_delta",
    "notes",
)

CI_FIELDS: tuple[str, ...] = (
    "policy_name",
    "episode_index",
    "metric",
    "n",
    "mean",
    "ci_low",
    "ci_high",
    "mean_ci",
    "confidence",
    "n_resamples",
)

ROLLING_WINDOW = 10
CONFIDENCE = 0.95
BOOTSTRAP_RESAMPLES = 1000
DEFAULT_SEEDS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9)
CURVE_CI_METRICS: tuple[str, ...] = (
    "reward",
    "cumulative_reward",
    "rolling_average_reward",
    "cumulative_false_positive_rate",
    "cumulative_abstention_rate",
    "cumulative_verified_reuse_rate",
    "regret_proxy_vs_oracle",
)
SUMMARY_METRICS: tuple[str, ...] = (
    "average_reward",
    "cumulative_reward",
    "false_positive_rate",
    "abstention_rate",
    "verified_reuse_rate",
    "regret_proxy_vs_oracle",
    "false_positive_adaptation_delta",
)


def _safe_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float, str)):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _reward_config_to_params(config: RewardConfig) -> dict[str, float]:
    return {
        "alpha": float(config.alpha),
        "beta": float(config.beta),
        "kappa": float(config.kappa),
        "gamma": float(config.gamma),
        "delta": float(config.delta),
        "eta": float(config.eta),
        "lambda_token": float(config.lambda_token),
    }


def _apply_reward_override(config: Mapping[str, Any], override: RewardConfig | None) -> dict[str, Any]:
    updated = dict(config)
    if override is not None:
        updated["reward_parameters"] = _reward_config_to_params(override)
    return updated


def load_reward_override(path: str | Path | None) -> RewardConfig | None:
    """Load an optional reward override from direct or method-style JSON."""

    if path is None or str(path).strip() == "":
        return None
    payload = load_json_config(path)
    if "reward_parameters" in payload:
        return reward_config_from_method_config(payload)
    return load_reward_config(path)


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


def _policy_for_method(
    policy_name: str,
    configs: Mapping[str, Mapping[str, Any]],
    default_config: Mapping[str, Any],
    seed: int,
    reward_override: RewardConfig | None,
) -> tuple[ReplayPolicy, dict[str, Any], RewardConfig]:
    config = _apply_reward_override(configs.get(policy_name, default_config), reward_override)
    policy = build_experiment_policy(policy_name, config, seed)
    reward_config = reward_config_from_method_config(config)
    return policy, config, reward_config


def _oracle_cumulative_by_seed(
    events: Sequence[Mapping[str, Any]],
    configs: Mapping[str, Mapping[str, Any]],
    default_config: Mapping[str, Any],
    seeds: Sequence[int],
    reward_override: RewardConfig | None,
) -> dict[int, list[float]]:
    oracle_by_seed: dict[int, list[float]] = {}
    for seed in seeds:
        curve_rows, _summary = replay_policy_learning_curve(
            "oracle_upper_bound",
            events,
            configs,
            default_config,
            seed=int(seed),
            oracle_cumulative_rewards=None,
            reward_override=reward_override,
        )
        oracle_by_seed[int(seed)] = [_safe_float(row["cumulative_reward"]) for row in curve_rows]
    return oracle_by_seed


def replay_policy_learning_curve(
    policy_name: str,
    events: Sequence[Mapping[str, Any]],
    configs: Mapping[str, Mapping[str, Any]],
    default_config: Mapping[str, Any],
    *,
    seed: int,
    oracle_cumulative_rewards: Sequence[float] | None,
    reward_override: RewardConfig | None,
) -> tuple[list[dict[str, object]], dict[str, float]]:
    """Replay one policy/seed and return learning-curve rows plus final metrics."""

    policy, _config, reward_config = _policy_for_method(
        policy_name,
        configs,
        default_config,
        int(seed),
        reward_override,
    )
    if hasattr(policy, "reset"):
        policy.reset(int(seed))

    rows: list[dict[str, object]] = []
    rewards: list[float] = []
    cumulative_reward = 0.0
    false_positive_count = 0
    abstention_count = 0
    verified_fix_count = 0

    for zero_index, event in enumerate(events):
        context = _context_from_event(event)
        actions = _actions_from_event(event)
        metadata = dict(_event_mapping(event))
        decision = _select_action(policy, context, actions, metadata)
        selected_action = decision.action_key
        validate_action(selected_action)
        derived_feedback = derive_feedback_type(selected_action, event)
        latency_ms = _latency_for_action(selected_action, event)
        token_cost = _token_cost_for_action(selected_action, event)
        reward = compute_reward(
            derived_feedback,
            latency_cost=latency_ms,
            token_cost=token_cost,
            config=reward_config,
        )
        policy.update(decision, reward)

        episode_number = zero_index + 1
        reward_value = float(reward.total_reward)
        rewards.append(reward_value)
        cumulative_reward += reward_value
        false_positive_seen = derived_feedback == "false_positive"
        action_metadata = get_action_metadata(selected_action)
        abstain_selected = bool(action_metadata.get("is_abstention"))
        verified_fix_seen = derived_feedback == "fix_verified"
        false_positive_count += int(false_positive_seen)
        abstention_count += int(abstain_selected)
        verified_fix_count += int(verified_fix_seen)
        rolling_slice = rewards[-ROLLING_WINDOW:]
        oracle_cumulative = (
            _safe_float(oracle_cumulative_rewards[zero_index])
            if oracle_cumulative_rewards is not None and zero_index < len(oracle_cumulative_rewards)
            else cumulative_reward
        )
        rows.append(
            {
                "episode_index": episode_number,
                "seed": int(seed),
                "policy_name": policy_name,
                "selected_action": selected_action,
                "reward": _round_metric(reward_value),
                "cumulative_reward": _round_metric(cumulative_reward),
                "rolling_average_reward": _round_metric(math.fsum(rolling_slice) / float(len(rolling_slice))),
                "false_positive_seen": false_positive_seen,
                "cumulative_false_positive_rate": _round_metric(false_positive_count / float(episode_number)),
                "abstain_selected": abstain_selected,
                "cumulative_abstention_rate": _round_metric(abstention_count / float(episode_number)),
                "verified_fix_seen": verified_fix_seen,
                "cumulative_verified_reuse_rate": _round_metric(verified_fix_count / float(episode_number)),
                "regret_proxy_vs_oracle": _round_metric(regret_proxy_vs_oracle(cumulative_reward, oracle_cumulative)),
            }
        )

    summary = _summarize_run(rows)
    return rows, summary


def _summarize_run(rows: Sequence[Mapping[str, object]]) -> dict[str, float]:
    if not rows:
        return {metric: 0.0 for metric in SUMMARY_METRICS}
    final = rows[-1]
    rewards = [_safe_float(row.get("reward")) for row in rows]
    half = max(len(rows) // 2, 1)
    first_half = rows[:half]
    second_half = rows[half:] or rows[half - 1 :]
    first_fp = sum(1.0 for row in first_half if bool(row.get("false_positive_seen"))) / float(len(first_half))
    second_fp = sum(1.0 for row in second_half if bool(row.get("false_positive_seen"))) / float(len(second_half))
    return {
        "average_reward": math.fsum(rewards) / float(len(rewards)),
        "cumulative_reward": _safe_float(final.get("cumulative_reward")),
        "false_positive_rate": _safe_float(final.get("cumulative_false_positive_rate")),
        "abstention_rate": _safe_float(final.get("cumulative_abstention_rate")),
        "verified_reuse_rate": _safe_float(final.get("cumulative_verified_reuse_rate")),
        "regret_proxy_vs_oracle": _safe_float(final.get("regret_proxy_vs_oracle")),
        "false_positive_adaptation_delta": second_fp - first_fp,
    }


def evaluate_bandit_replay(
    data_dir: str | Path,
    config_dir: str | Path = "configs/rl",
    *,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    reward_config_path: str | Path | None = None,
    policy_names: Sequence[str] = BANDIT_POLICIES,
) -> dict[str, Any]:
    """Run all requested bandit policies and return summaries plus curves."""

    replay_path = Path(data_dir) / "feedback_replay.jsonl"
    if not replay_path.exists():
        raise FileNotFoundError(f"feedback replay not found: {replay_path}")
    events = load_replay_events(replay_path)
    configs = load_method_configs(config_dir)
    # The oracle row has no file of its own and runs on reward_default.
    require_method_configs(
        configs, ["reward_default" if name == "oracle_upper_bound" else name for name in policy_names], config_dir
    )
    default_config = configs.get("reward_default", {})
    seed_list = [int(seed) for seed in seeds] or list(DEFAULT_SEEDS)
    reward_override = load_reward_override(reward_config_path)

    oracle_by_seed = _oracle_cumulative_by_seed(
        events,
        configs,
        default_config,
        seed_list,
        reward_override,
    )

    learning_curve_rows: list[dict[str, object]] = []
    by_policy_seed: dict[str, list[dict[str, float]]] = {policy: [] for policy in policy_names}
    for policy_name in policy_names:
        for seed in seed_list:
            oracle_cumulative = None if policy_name == "oracle_upper_bound" else oracle_by_seed[int(seed)]
            rows, summary = replay_policy_learning_curve(
                str(policy_name),
                events,
                configs,
                default_config,
                seed=int(seed),
                oracle_cumulative_rewards=oracle_cumulative,
                reward_override=reward_override,
            )
            learning_curve_rows.extend(rows)
            by_policy_seed[str(policy_name)].append(summary)

    learning_curve_ci = _build_learning_curve_ci_rows(learning_curve_rows, policy_names)
    summary_rows, summaries = _build_result_rows(by_policy_seed, policy_names, seed_list, len(events))
    diagnostics = _build_diagnostics(summaries)
    return {
        "policies": list(policy_names),
        "seeds": seed_list,
        "episode_count": len(events),
        "results": summary_rows,
        "summaries": summaries,
        "by_policy_seed": by_policy_seed,
        "learning_curve": learning_curve_rows,
        "learning_curve_ci": learning_curve_ci,
        "diagnostics": diagnostics,
        "rolling_window": ROLLING_WINDOW,
        "reward_override": str(reward_config_path) if reward_config_path else "",
        "offline_limitation": OFFLINE_LIMITATION_NOTE,
    }


def _build_learning_curve_ci_rows(
    rows: Sequence[Mapping[str, object]],
    policy_names: Sequence[str],
) -> list[dict[str, object]]:
    ci_rows: list[dict[str, object]] = []
    max_episode = max((int(_safe_float(row.get("episode_index"))) for row in rows), default=0)
    for policy_index, policy_name in enumerate(policy_names):
        policy_rows = [row for row in rows if str(row.get("policy_name")) == str(policy_name)]
        for episode_index in range(1, max_episode + 1):
            episode_rows = [
                row
                for row in policy_rows
                if int(_safe_float(row.get("episode_index"))) == episode_index
            ]
            for metric_index, metric in enumerate(CURVE_CI_METRICS):
                values = [_safe_float(row.get(metric)) for row in episode_rows]
                summary = summarize_mean_ci(
                    values,
                    n_resamples=BOOTSTRAP_RESAMPLES,
                    confidence=CONFIDENCE,
                    seed=50_000 + policy_index * 1_000 + episode_index * 10 + metric_index,
                )
                ci_rows.append(
                    {
                        "policy_name": str(policy_name),
                        "episode_index": episode_index,
                        "metric": metric,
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
                    }
                )
    return ci_rows


def _build_result_rows(
    by_policy_seed: Mapping[str, Sequence[Mapping[str, float]]],
    policy_names: Sequence[str],
    seeds: Sequence[int],
    episode_count: int,
) -> tuple[list[dict[str, object]], dict[str, dict[str, Any]]]:
    rows: list[dict[str, object]] = []
    summaries: dict[str, dict[str, Any]] = {}
    seed_label = ",".join(str(seed) for seed in seeds)
    for policy_index, policy_name in enumerate(policy_names):
        run_summaries = by_policy_seed.get(str(policy_name), [])
        summaries[str(policy_name)] = {}
        row: dict[str, object] = {
            "policy_name": str(policy_name),
            "seeds": seed_label,
            "episode_count": int(episode_count),
            "notes": "mean [95% CI] over deterministic seeds",
        }
        for metric_index, metric in enumerate(SUMMARY_METRICS):
            values = [_safe_float(summary.get(metric)) for summary in run_summaries]
            summary = summarize_mean_ci(
                values,
                n_resamples=BOOTSTRAP_RESAMPLES,
                confidence=CONFIDENCE,
                seed=70_000 + policy_index * 100 + metric_index,
            )
            summaries[str(policy_name)][metric] = dict(summary)
            row[metric] = format_mean_ci(
                float(summary["mean"]),
                float(summary["ci_low"]),
                float(summary["ci_high"]),
                precision=3,
            )
        rows.append(row)
    return rows, summaries


def _summary_mean(summaries: Mapping[str, Mapping[str, Mapping[str, float]]], policy: str, metric: str) -> float:
    return _safe_float(summaries.get(policy, {}).get(metric, {}).get("mean"))


def _build_diagnostics(summaries: Mapping[str, Mapping[str, Mapping[str, float]]]) -> dict[str, object]:
    oracle_reward = _summary_mean(summaries, "oracle_upper_bound", "cumulative_reward")
    diagnostics: dict[str, object] = {
        "oracle_cumulative_reward_mean": oracle_reward,
        "lowest_false_positive_policy": "",
        "lowest_false_positive_rate": math.nan,
        "best_cumulative_reward_policy": "",
        "best_cumulative_reward": math.nan,
    }
    candidates = [policy for policy in BANDIT_POLICIES if policy in summaries]
    if candidates:
        lowest_fp_policy = min(candidates, key=lambda policy: _summary_mean(summaries, policy, "false_positive_rate"))
        best_reward_policy = max(candidates, key=lambda policy: _summary_mean(summaries, policy, "cumulative_reward"))
        diagnostics.update(
            {
                "lowest_false_positive_policy": lowest_fp_policy,
                "lowest_false_positive_rate": _summary_mean(summaries, lowest_fp_policy, "false_positive_rate"),
                "best_cumulative_reward_policy": best_reward_policy,
                "best_cumulative_reward": _summary_mean(summaries, best_reward_policy, "cumulative_reward"),
                "full_rscb_mc_oracle_gap": oracle_reward
                - _summary_mean(summaries, "full_rscb_mc", "cumulative_reward"),
                "risk_sensitive_thompson_fp_rate": _summary_mean(
                    summaries,
                    "risk_sensitive_thompson",
                    "false_positive_rate",
                ),
                "full_rscb_mc_fp_rate": _summary_mean(summaries, "full_rscb_mc", "false_positive_rate"),
            }
        )
    return diagnostics


def write_bandit_replay_outputs(results: Mapping[str, Any], output_dir: str | Path) -> None:
    """Write requested CSV/JSON/Markdown artifacts."""

    directory = ensure_dir(output_dir)
    learning_curve = _as_mapping_sequence(results.get("learning_curve", []))
    learning_curve_ci = _as_mapping_sequence(results.get("learning_curve_ci", []))
    summary_rows = _as_mapping_sequence(results.get("results", []))

    write_csv(directory / "bandit_replay_results.csv", summary_rows, fieldnames=RESULT_FIELDS)
    write_json(
        directory / "bandit_replay_results.json",
        {
            "policies": results.get("policies", []),
            "seeds": results.get("seeds", []),
            "episode_count": results.get("episode_count", 0),
            "rolling_window": results.get("rolling_window", ROLLING_WINDOW),
            "results": summary_rows,
            "summaries": results.get("summaries", {}),
            "diagnostics": results.get("diagnostics", {}),
            "reward_override": results.get("reward_override", ""),
            "offline_limitation": results.get("offline_limitation", OFFLINE_LIMITATION_NOTE),
        },
    )
    write_markdown_report(directory / "bandit_replay_results.md", results)
    write_csv(directory / "bandit_learning_curve.csv", learning_curve, fieldnames=LEARNING_CURVE_FIELDS)
    write_csv(directory / "bandit_learning_curve_ci.csv", learning_curve_ci, fieldnames=CI_FIELDS)
    write_stage_report(directory / "stage_11_bandit_replay_learning_curve.md", results)


def _as_mapping_sequence(rows: object) -> list[Mapping[str, Any]]:
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return []
    return [row for row in rows if isinstance(row, Mapping)]


def _markdown_table(rows: Sequence[Mapping[str, object]], headers: Sequence[str]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(row.get(header, "")) for header in headers) + " |")
    return "\n".join(lines)


def _diagnostic_float(diagnostics: Mapping[str, object], key: str) -> float:
    return _safe_float(diagnostics.get(key), math.nan)


def write_markdown_report(path: str | Path, results: Mapping[str, Any]) -> None:
    diagnostics = results.get("diagnostics", {})
    diagnostic_map = diagnostics if isinstance(diagnostics, Mapping) else {}
    summary_rows = _as_mapping_sequence(results.get("results", []))
    main_headers = (
        "policy_name",
        "cumulative_reward",
        "regret_proxy_vs_oracle",
        "false_positive_rate",
        "abstention_rate",
        "verified_reuse_rate",
        "false_positive_adaptation_delta",
    )
    lines = [
        "# Bandit Replay and Learning Curve Results",
        "",
        "## Main table",
        "",
        _markdown_table(summary_rows, main_headers),
        "",
        "## Learning curve artifacts",
        "",
        "- `bandit_learning_curve.csv`: one row per policy/seed/episode.",
        "- `bandit_learning_curve_ci.csv`: per-episode bootstrap mean confidence intervals across seeds.",
        "",
        "## False-positive adaptation",
        "",
        (
            "False-positive adaptation delta is the second-half false-positive rate minus "
            "the first-half false-positive rate for each policy/seed, averaged over seeds. "
            "Negative values indicate fewer false positives later in replay."
        ),
        f"- Lowest false-positive policy: {diagnostic_map.get('lowest_false_positive_policy', '')}",
        f"- Lowest false-positive rate: {_round_metric(_diagnostic_float(diagnostic_map, 'lowest_false_positive_rate'))}",
        f"- risk_sensitive_thompson false-positive rate: {_round_metric(_diagnostic_float(diagnostic_map, 'risk_sensitive_thompson_fp_rate'))}",
        f"- full_rscb_mc false-positive rate: {_round_metric(_diagnostic_float(diagnostic_map, 'full_rscb_mc_fp_rate'))}",
        "",
        "## Oracle regret proxy",
        "",
        f"- Best cumulative-reward policy: {diagnostic_map.get('best_cumulative_reward_policy', '')}",
        f"- Full RSCB-MC oracle gap: {_round_metric(_diagnostic_float(diagnostic_map, 'full_rscb_mc_oracle_gap'))}",
        "",
        "## Offline replay limitation",
        "",
        str(results.get("offline_limitation", OFFLINE_LIMITATION_NOTE)),
        "Action-conditioned rewards are deterministic replay proxies, not observed live counterfactual outcomes.",
        "",
    ]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def write_stage_report(path: str | Path, results: Mapping[str, Any]) -> None:
    lines = [
        "# Stage 11 — Bandit Replay and Learning Curve",
        "",
        "Status: generated by `experiments/run_bandit_replay.py`.",
        f"Policies: {', '.join(str(policy) for policy in results.get('policies', []))}.",
        f"Seeds: {', '.join(str(seed) for seed in results.get('seeds', []))}.",
        f"Replay episodes per policy/seed: {results.get('episode_count', 0)}.",
        f"Rolling average window: {results.get('rolling_window', ROLLING_WINDOW)} episodes.",
        "",
        "Outputs:",
        "- `bandit_replay_results.csv`",
        "- `bandit_replay_results.json`",
        "- `bandit_replay_results.md`",
        "- `bandit_learning_curve.csv`",
        "- `bandit_learning_curve_ci.csv`",
        "",
        "Learning curve fields:",
        "- `episode_index`, `seed`, `policy_name`, `selected_action`, `reward`, `cumulative_reward`",
        "- `rolling_average_reward`, `false_positive_seen`, `cumulative_false_positive_rate`",
        "- `abstain_selected`, `cumulative_abstention_rate`, `verified_fix_seen`",
        "- `cumulative_verified_reuse_rate`, `regret_proxy_vs_oracle`",
        "",
        "RL audit notes:",
        "- State is reconstructed as `RLContext` from `context_features`.",
        "- Actions are validated against `codex_issue_memory.rl.actions` before selection and after policy output.",
        "- `abstain_selected` follows action metadata and is true only for the explicit `abstain` action.",
        "- Actor/policy updates happen once per selected action using the same reward used for logging.",
        "- Regret is a proxy against an offline oracle upper bound, not a causal off-policy estimator.",
        "",
        "Limitation:",
        f"- {results.get('offline_limitation', OFFLINE_LIMITATION_NOTE)}",
        "",
    ]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def _json_default(value: object) -> object:
    if isinstance(value, RewardConfig):
        return asdict(value)
    return str(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic bandit replay learning-curve experiment.")
    parser.add_argument("--data-dir", default="data/paper_seed", help="Directory containing feedback_replay.jsonl.")
    parser.add_argument("--config-dir", default="configs/rl", help="Directory containing RL method JSON configs.")
    parser.add_argument("--output-dir", default="reports/paper", help="Directory for paper reports.")
    parser.add_argument("--seeds", default=",".join(str(seed) for seed in DEFAULT_SEEDS), help="Comma-separated deterministic seeds.")
    parser.add_argument(
        "--reward-config",
        default="",
        help="Optional direct reward JSON or method JSON whose reward_parameters override configs/rl.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    results = evaluate_bandit_replay(
        args.data_dir,
        args.config_dir,
        seeds=parse_seeds(str(args.seeds)),
        reward_config_path=str(args.reward_config) or None,
        policy_names=BANDIT_POLICIES,
    )
    # Ensure results remain JSON-safe even if future callers add typed values.
    json.dumps(results.get("diagnostics", {}), default=_json_default)
    write_bandit_replay_outputs(results, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
