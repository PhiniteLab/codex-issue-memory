#!/usr/bin/env python3
"""Generate paper figures from deterministic experiment artifacts.

The script never treats missing plotting dependencies or missing inputs as fatal.
Instead it writes a stage report enumerating generated and skipped figures.
"""

from __future__ import annotations

import argparse
import csv
import importlib
import json
import math
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
EXPERIMENTS = ROOT / "experiments"
for candidate in (SRC, EXPERIMENTS):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from codex_issue_memory.evaluation.io import ensure_dir  # noqa: E402

DEFAULT_RESULTS_DIR = ROOT / "reports" / "paper"
DEFAULT_FIGURES_DIRNAME = "figures"
DEFAULT_REPORT_NAME = "stage_16_report_plots.md"
DEFAULT_DPI = 320

DISPLAY_NAMES = {
    "lexical_only": "Lexical only",
    "static_hybrid": "Static hybrid",
    "static_hybrid_with_abstention": "Static hybrid + abstain",
    "epsilon_greedy": "ε-greedy",
    "ucb1": "UCB1",
    "thompson": "Thompson",
    "linucb": "LinUCB",
    "risk_sensitive_thompson": "Risk-sensitive Thompson",
    "full_rscb_mc": "Full RSCB-MC",
    "oracle_upper_bound": "Oracle upper bound",
    "minus_hashed_retrieval": "No hashed retrieval",
    "minus_failure_family_features": "No failure-family features",
    "minus_entity_features": "No entity features",
    "minus_session_memory": "No session memory",
    "minus_abstention": "No abstention",
    "minus_contextual_bandit": "No contextual bandit",
    "minus_false_positive_penalty": "No FP penalty",
    "minus_risk_sensitive_objective": "No risk-sensitive objective",
    "minus_token_cost_penalty": "No token-cost penalty",
    "static_hybrid_only": "Static hybrid only",
    "no_memory": "No memory",
    "short_hint": "Short hint",
    "top1_resolution": "Top-1 resolution",
    "top3_summary": "Top-3 summary",
    "full_episode_trace": "Full episode trace",
}

SERIES_COLORS = {
    "lexical_only": "#4D4D4D",
    "static_hybrid": "#E69F00",
    "static_hybrid_with_abstention": "#F0C987",
    "epsilon_greedy": "#7F7F7F",
    "ucb1": "#56B4E9",
    "thompson": "#6B8FD6",
    "linucb": "#CC79A7",
    "risk_sensitive_thompson": "#009E73",
    "full_rscb_mc": "#0072B2",
    "oracle_upper_bound": "#D55E00",
    "no_memory": "#4D4D4D",
    "short_hint": "#009E73",
    "top1_resolution": "#56B4E9",
    "top3_summary": "#E69F00",
    "full_episode_trace": "#CC79A7",
}

PREFERRED_ORDER = [
    "lexical_only",
    "static_hybrid",
    "static_hybrid_with_abstention",
    "epsilon_greedy",
    "ucb1",
    "thompson",
    "linucb",
    "risk_sensitive_thompson",
    "full_rscb_mc",
    "oracle_upper_bound",
]
HIGHLIGHT_SERIES = {"risk_sensitive_thompson", "full_rscb_mc", "oracle_upper_bound"}


@dataclass(frozen=True, slots=True)
class PlotStatus:
    figure_name: str
    status: str
    reason: str = ""


@dataclass(frozen=True, slots=True)
class SummaryStat:
    mean: float
    low: float | None = None
    high: float | None = None


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _coerce_float(value: object) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text or text.lower() in {"nan", "not_applicable"}:
            return math.nan
        if "[" in text:
            text = text.split("[", 1)[0].strip()
        try:
            return float(text)
        except ValueError:
            return math.nan
    return math.nan


def _parse_summary_stat(value: object) -> SummaryStat:
    mean = _coerce_float(value)
    if not isinstance(value, str):
        return SummaryStat(mean)
    text = value.strip()
    if not text or "[" not in text or "]" not in text:
        return SummaryStat(mean)
    interval_text = text.split("[", 1)[1].split("]", 1)[0]
    parts = [part.strip() for part in interval_text.split(",")]
    if len(parts) != 2:
        return SummaryStat(mean)
    low = _coerce_float(parts[0])
    high = _coerce_float(parts[1])
    if math.isnan(low) or math.isnan(high):
        return SummaryStat(mean)
    return SummaryStat(mean=mean, low=low, high=high)


def _display_name(name: object) -> str:
    text = str(name or "")
    if text in DISPLAY_NAMES:
        return DISPLAY_NAMES[text]
    return text.replace("_", " ").strip().title()


def _fallback_color(name: str) -> str:
    palette = ["#000000", "#009E73", "#56B4E9", "#E69F00", "#CC79A7", "#0072B2", "#D55E00"]
    index = sum(ord(char) for char in name) % len(palette)
    return palette[index]


def _series_color(name: object) -> str:
    text = str(name or "")
    return SERIES_COLORS.get(text, _fallback_color(text))


def _series_sort_key(name: object) -> tuple[int, str]:
    text = str(name or "")
    try:
        return (PREFERRED_ORDER.index(text), text)
    except ValueError:
        return (len(PREFERRED_ORDER), text)


def _format_value(value: float, *, percent: bool = False, precision: int = 3) -> str:
    if math.isnan(value):
        return "NA"
    if percent:
        return f"{value * 100:.1f}%"
    return f"{value:.{precision}f}"


def _annotation_offset(name: object) -> tuple[int, int]:
    offsets = {
        "static_hybrid": (8, 10),
        "static_hybrid_with_abstention": (8, -16),
        "full_rscb_mc": (8, 10),
        "risk_sensitive_thompson": (8, -14),
        "oracle_upper_bound": (8, 10),
        "no_memory": (8, -16),
        "short_hint": (8, 10),
        "top1_resolution": (8, -16),
        "top3_summary": (8, 10),
        "full_episode_trace": (8, -16),
    }
    return offsets.get(str(name or ""), (8, 8))


def _style_axes(ax: Any, *, grid_axis: str = "both") -> None:
    ax.grid(True, axis=grid_axis, alpha=0.22, linestyle="--", linewidth=0.8)
    spines = getattr(ax, "spines", None)
    if isinstance(spines, Mapping):
        for name in ("top", "right"):
            spine = spines.get(name)
            if spine is not None and hasattr(spine, "set_visible"):
                spine.set_visible(False)


def _set_percent_axis(ax: Any, *, x: bool = False, y: bool = False) -> None:
    apply_x = x and hasattr(ax, "xaxis")
    apply_y = y and hasattr(ax, "yaxis")
    if not (apply_x or apply_y):
        # Nothing to format (e.g. an injected stand-in axes): do not require matplotlib.
        return
    ticker = importlib.import_module("matplotlib.ticker")
    formatter = ticker.PercentFormatter(xmax=1.0, decimals=0)
    if apply_x:
        ax.xaxis.set_major_formatter(formatter)
    if apply_y:
        ax.yaxis.set_major_formatter(formatter)


def _annotate_horizontal_bars(ax: Any, bars: Sequence[Any], values: Sequence[float], *, percent: bool = False) -> None:
    if not isinstance(bars, Sequence):
        return
    finite_values = [value for value in values if not math.isnan(value)]
    if not finite_values:
        return
    span = max(finite_values + [0.0]) - min(finite_values + [0.0])
    pad = max(span * 0.025, 0.02 if percent else 0.4)
    for bar, value in zip(bars, values):
        if math.isnan(value):
            continue
        x_pos = value + pad if value >= 0 else value - pad
        ha = "left" if value >= 0 else "right"
        ax.text(
            x_pos,
            bar.get_y() + bar.get_height() / 2,
            _format_value(value, percent=percent, precision=2 if not percent else 1),
            va="center",
            ha=ha,
            fontsize=9,
            color="#1F2933",
        )


def _safe_annotate(ax: Any, text: str, xy: tuple[float, float], **kwargs: Any) -> None:
    annotate = getattr(ax, "annotate", None)
    if callable(annotate):
        annotate(text, xy, **kwargs)


def _safe_fill_between(ax: Any, *args: Any, **kwargs: Any) -> None:
    fill_between = getattr(ax, "fill_between", None)
    if callable(fill_between):
        fill_between(*args, **kwargs)


def _safe_axvline(ax: Any, *args: Any, **kwargs: Any) -> None:
    axvline = getattr(ax, "axvline", None)
    if callable(axvline):
        axvline(*args, **kwargs)


def _draw_horizontal_bars(ax: Any, positions: Sequence[int], values: Sequence[float], **kwargs: Any) -> Any:
    barh = getattr(ax, "barh", None)
    if callable(barh):
        return barh(positions, values, **kwargs)
    bar = getattr(ax, "bar", None)
    if callable(bar):
        return bar(positions, values, **kwargs)
    return ()


def _load_inputs(results_dir: Path) -> dict[str, Any]:
    payloads: dict[str, Any] = {}
    candidates = {
        "abstention_results": [results_dir / "abstention_results.json"],
        "algorithm_comparison_results": [results_dir / "algorithm_comparison_results.json"],
        "bandit_replay_results": [results_dir / "bandit_replay_results.json"],
        "bandit_learning_curve": [results_dir / "bandit_learning_curve.csv"],
        "reward_sensitivity": [results_dir / "reward_sensitivity_results.json", results_dir / "reward_sensitivity.json"],
        "ablation_results": [results_dir / "ablation_results.json"],
        "context_budget_results": [results_dir / "context_budget_results.json"],
    }
    for key, paths in candidates.items():
        chosen = next((path for path in paths if path.exists()), None)
        if chosen is None:
            continue
        payloads[key] = _read_json(chosen) if chosen.suffix == ".json" else _read_csv(chosen)
    return payloads


def _artifact_results(payload: object) -> list[Mapping[str, Any]]:
    if isinstance(payload, Mapping):
        results = payload.get("results", [])
        if isinstance(results, Sequence) and not isinstance(results, (str, bytes)):
            return [row for row in results if isinstance(row, Mapping)]
    return []


def _import_pyplot() -> Any:
    matplotlib = importlib.import_module("matplotlib")
    matplotlib.use("Agg", force=True)
    matplotlib.rcParams.update(
        {
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "savefig.facecolor": "white",
            "axes.titlesize": 14,
            "axes.titleweight": "semibold",
            "axes.labelsize": 11,
            "xtick.labelsize": 10,
            "ytick.labelsize": 10,
            "legend.fontsize": 9,
            "font.size": 10,
            "figure.dpi": DEFAULT_DPI,
        }
    )
    return importlib.import_module("matplotlib.pyplot")


def _finalize_plot(fig: Any, plt: Any, output_path: Path) -> None:
    fig.tight_layout()
    facecolor = fig.get_facecolor() if hasattr(fig, "get_facecolor") else "white"
    try:
        fig.savefig(output_path, dpi=DEFAULT_DPI, bbox_inches="tight", facecolor=facecolor)
    except TypeError:
        fig.savefig(output_path, dpi=DEFAULT_DPI)
    plt.close(fig)


def _plot_feedback_adaptation(plt: Any, output_path: Path, payloads: Mapping[str, Any]) -> PlotStatus:
    rows = payloads.get("bandit_learning_curve")
    if not isinstance(rows, Sequence):
        return PlotStatus(output_path.name, "skipped", "missing bandit_learning_curve.csv")
    grouped: dict[str, dict[float, list[float]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        policy = str(row.get("policy_name", "unknown"))
        episode_index = _coerce_float(row.get("episode_index"))
        reward = _coerce_float(row.get("rolling_average_reward"))
        if math.isnan(episode_index) or math.isnan(reward):
            continue
        grouped[policy][episode_index].append(reward)
    if not grouped:
        return PlotStatus(output_path.name, "skipped", "no learning-curve rows")

    fig, ax = plt.subplots(figsize=(9.4, 5.2))
    for policy in sorted(grouped, key=_series_sort_key):
        episode_map = grouped[policy]
        ordered_points = sorted(episode_map.items(), key=lambda item: item[0])
        x_values = [episode for episode, _ in ordered_points]
        means = [sum(values) / len(values) for _, values in ordered_points]
        lows = [min(values) for _, values in ordered_points]
        highs = [max(values) for _, values in ordered_points]
        color = _series_color(policy)
        is_highlight = policy in HIGHLIGHT_SERIES
        ax.plot(
            x_values,
            means,
            label=_display_name(policy),
            color=color,
            linewidth=2.8 if is_highlight else 1.7,
            alpha=1.0 if is_highlight else 0.7,
            marker="o",
            markersize=3.5 if is_highlight else 2.8,
        )
        if len(ordered_points) > 1:
            _safe_fill_between(ax, x_values, lows, highs, color=color, alpha=0.12 if is_highlight else 0.06)
        if is_highlight and x_values and means:
            _safe_annotate(
                ax,
                _display_name(policy),
                (x_values[-1], means[-1]),
                xytext=(8, 0),
                textcoords="offset points",
                color=color,
                fontsize=9,
                va="center",
                ha="left",
            )
    ax.set_title("Replay adaptation of rolling reward")
    ax.set_xlabel("Episode index")
    ax.set_ylabel("Rolling average reward")
    _style_axes(ax, grid_axis="both")
    if hasattr(ax, "margins"):
        ax.margins(x=0.02)
    ax.legend(loc="lower right", frameon=False, ncol=2)
    _finalize_plot(fig, plt, output_path)
    return PlotStatus(output_path.name, "generated")


def _plot_risk_coverage(plt: Any, output_path: Path, payloads: Mapping[str, Any]) -> PlotStatus:
    payload = payloads.get("abstention_results")
    points = payload.get("risk_coverage_points", []) if isinstance(payload, Mapping) else []
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in points:
        if isinstance(row, Mapping):
            grouped[str(row.get("method", "unknown"))].append(row)
    if not grouped:
        return PlotStatus(output_path.name, "skipped", "missing abstention risk_coverage_points")

    summary_rows = {
        str(row.get("method", "unknown")): row
        for row in _artifact_results(payload)
        if str(row.get("status", "")) == "applicable"
    }
    fig, ax = plt.subplots(figsize=(8.6, 5.0))
    for method in sorted(grouped, key=_series_sort_key):
        method_rows = grouped[method]
        ordered = sorted(method_rows, key=lambda row: _coerce_float(row.get("coverage")))
        x_values = [_coerce_float(row.get("coverage")) for row in ordered]
        y_values = [_coerce_float(row.get("risk")) for row in ordered]
        color = _series_color(method)
        ax.plot(
            x_values,
            y_values,
            marker="o",
            markersize=3.2,
            linewidth=2.4 if method in HIGHLIGHT_SERIES else 1.8,
            alpha=1.0 if method in HIGHLIGHT_SERIES else 0.72,
            color=color,
            label=_display_name(method),
        )
        summary = summary_rows.get(method)
        if summary is not None:
            point_x = _coerce_float(summary.get("coverage"))
            point_y = _coerce_float(summary.get("risk"))
            if not math.isnan(point_x) and not math.isnan(point_y):
                ax.scatter(point_x, point_y, s=70, color=color, edgecolor="white", linewidth=1.2, zorder=4)
                if method in {"static_hybrid", "risk_sensitive_thompson", "full_rscb_mc", "oracle_upper_bound"}:
                    _safe_annotate(
                        ax,
                        _display_name(method),
                        (point_x, point_y),
                        xytext=_annotation_offset(method),
                        textcoords="offset points",
                        fontsize=9,
                        color=color,
                    )
    ax.set_title("Risk-coverage frontier for abstention policies")
    ax.set_xlabel("Coverage")
    ax.set_ylabel("Risk")
    if hasattr(ax, "set_xlim"):
        ax.set_xlim(-0.02, 1.05)
    if hasattr(ax, "set_ylim"):
        ax.set_ylim(-0.02, 1.05)
    _set_percent_axis(ax, x=True, y=True)
    _style_axes(ax, grid_axis="both")
    ax.legend(loc="upper left", frameon=False, ncol=2)
    _finalize_plot(fig, plt, output_path)
    return PlotStatus(output_path.name, "generated")


def _plot_algorithm_metric(plt: Any, output_path: Path, payloads: Mapping[str, Any], *, metric: str, title: str, xlabel: str, percent: bool = False) -> PlotStatus:
    rows = _artifact_results(payloads.get("algorithm_comparison_results"))
    if not rows:
        return PlotStatus(output_path.name, "skipped", "missing algorithm_comparison_results.json")

    labels: list[str] = []
    values: list[float] = []
    lower_errors: list[float] = []
    upper_errors: list[float] = []
    for row in rows:
        label = str(row.get("method", ""))
        stat = _parse_summary_stat(row.get(metric))
        labels.append(label)
        values.append(stat.mean)
        lower_errors.append(max(stat.mean - stat.low, 0.0) if stat.low is not None and not math.isnan(stat.mean) else 0.0)
        upper_errors.append(max(stat.high - stat.mean, 0.0) if stat.high is not None and not math.isnan(stat.mean) else 0.0)
    if not labels or all(math.isnan(value) for value in values):
        return PlotStatus(output_path.name, "skipped", f"metric `{metric}` unavailable")

    positions = list(range(len(labels)))
    fig, ax = plt.subplots(figsize=(9.8, 5.7))
    colors = [_series_color(label) for label in labels]
    has_error_bars = any(error > 0 for error in lower_errors + upper_errors)
    bars = _draw_horizontal_bars(
        ax,
        positions,
        values,
        xerr=[lower_errors, upper_errors] if has_error_bars else None,
        color=colors,
        alpha=0.92,
        edgecolor="white",
        linewidth=0.9,
        error_kw={"elinewidth": 1.0, "ecolor": "#4B5563", "capsize": 3},
    )
    if hasattr(ax, "set_yticks"):
        ax.set_yticks(positions, [_display_name(label) for label in labels])
    if hasattr(ax, "invert_yaxis"):
        ax.invert_yaxis()
    _safe_axvline(ax, 0, color="#9AA5B1", linewidth=1.0)
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    if percent:
        _set_percent_axis(ax, x=True)
    _style_axes(ax, grid_axis="x")
    _annotate_horizontal_bars(ax, bars, values, percent=percent)
    _finalize_plot(fig, plt, output_path)
    return PlotStatus(output_path.name, "generated")


def _plot_bandit_regret(plt: Any, output_path: Path, payloads: Mapping[str, Any]) -> PlotStatus:
    rows = _artifact_results(payloads.get("bandit_replay_results"))
    if not rows:
        return PlotStatus(output_path.name, "skipped", "missing bandit_replay_results.json")

    labels: list[str] = []
    values: list[float] = []
    lower_errors: list[float] = []
    upper_errors: list[float] = []
    for row in rows:
        label = str(row.get("policy_name", ""))
        stat = _parse_summary_stat(row.get("regret_proxy_vs_oracle"))
        labels.append(label)
        values.append(stat.mean)
        lower_errors.append(max(stat.mean - stat.low, 0.0) if stat.low is not None and not math.isnan(stat.mean) else 0.0)
        upper_errors.append(max(stat.high - stat.mean, 0.0) if stat.high is not None and not math.isnan(stat.mean) else 0.0)
    if not labels or all(math.isnan(value) for value in values):
        return PlotStatus(output_path.name, "skipped", "regret_proxy_vs_oracle unavailable")

    positions = list(range(len(labels)))
    fig, ax = plt.subplots(figsize=(9.3, 5.1))
    bars = _draw_horizontal_bars(
        ax,
        positions,
        values,
        xerr=[lower_errors, upper_errors] if any(error > 0 for error in lower_errors + upper_errors) else None,
        color=[_series_color(label) for label in labels],
        alpha=0.92,
        edgecolor="white",
        linewidth=0.9,
        error_kw={"elinewidth": 1.0, "ecolor": "#4B5563", "capsize": 3},
    )
    if hasattr(ax, "set_yticks"):
        ax.set_yticks(positions, [_display_name(label) for label in labels])
    if hasattr(ax, "invert_yaxis"):
        ax.invert_yaxis()
    _safe_axvline(ax, 0, color="#9AA5B1", linewidth=1.0)
    ax.set_title("Regret proxy versus oracle upper bound")
    ax.set_xlabel("Regret proxy")
    _style_axes(ax, grid_axis="x")
    _annotate_horizontal_bars(ax, bars, values)
    _finalize_plot(fig, plt, output_path)
    return PlotStatus(output_path.name, "generated")


def _plot_ablation(plt: Any, output_path: Path, payloads: Mapping[str, Any]) -> PlotStatus:
    rows = [row for row in _artifact_results(payloads.get("ablation_results")) if str(row.get("status", "")) == "applicable"]
    if not rows:
        return PlotStatus(output_path.name, "skipped", "missing applicable ablation rows")
    labels = [str(row.get("variant", "")) for row in rows]
    values = [_coerce_float(row.get("cumulative_reward")) for row in rows]
    if not labels or all(math.isnan(value) for value in values):
        return PlotStatus(output_path.name, "skipped", "cumulative_reward unavailable for applicable ablation rows")
    positions = list(range(len(labels)))
    fig, ax = plt.subplots(figsize=(10.2, 6.6))
    bars = _draw_horizontal_bars(
        ax,
        positions,
        values,
        color=[_series_color(label) for label in labels],
        alpha=0.92,
        edgecolor="white",
        linewidth=0.9,
    )
    if hasattr(ax, "set_yticks"):
        ax.set_yticks(positions, [_display_name(label) for label in labels])
    if hasattr(ax, "invert_yaxis"):
        ax.invert_yaxis()
    _safe_axvline(ax, 0, color="#9AA5B1", linewidth=1.0)
    ax.set_title("Ablation impact on cumulative reward")
    ax.set_xlabel("Cumulative reward")
    _style_axes(ax, grid_axis="x")
    _annotate_horizontal_bars(ax, bars, values)
    _finalize_plot(fig, plt, output_path)
    return PlotStatus(output_path.name, "generated")


def _plot_reward_sensitivity(plt: Any, output_path: Path, payloads: Mapping[str, Any]) -> PlotStatus:
    payload = payloads.get("reward_sensitivity")
    trend_rows = payload.get("fp_penalty_trend", []) if isinstance(payload, Mapping) else []
    rows = [row for row in trend_rows if isinstance(row, Mapping)]
    if not rows:
        return PlotStatus(output_path.name, "skipped", "missing reward_sensitivity fp_penalty_trend")
    ordered = sorted(rows, key=lambda row: _coerce_float(row.get("false_positive_penalty")))
    x_values = [_coerce_float(row.get("false_positive_penalty")) for row in ordered]
    y_values = [_coerce_float(row.get("risk_adjusted_utility")) for row in ordered]
    fig, ax = plt.subplots(figsize=(8.0, 4.8))
    color = _series_color("full_rscb_mc")
    ax.plot(x_values, y_values, marker="o", linewidth=2.6, color=color)
    for x_value, y_value in zip(x_values, y_values):
        _safe_annotate(
            ax,
            _format_value(y_value, precision=2),
            (x_value, y_value),
            xytext=(0, 8),
            textcoords="offset points",
            ha="center",
            color=color,
            fontsize=9,
        )
    if y_values and max(y_values) - min(y_values) < 1e-9:
        text = getattr(ax, "text", None)
        if callable(text) and hasattr(ax, "transAxes"):
            text(
                0.98,
                0.08,
                "Flat curve: smoke replay yields the same action trace across this penalty sweep.",
                transform=ax.transAxes,
                ha="right",
                va="bottom",
                fontsize=9,
                color="#374151",
                bbox={"boxstyle": "round,pad=0.3", "facecolor": "#F3F4F6", "edgecolor": "#D1D5DB"},
            )
    ax.set_title("Reward sensitivity to false-positive penalty")
    ax.set_xlabel("False-positive penalty")
    ax.set_ylabel("Risk-adjusted utility")
    _style_axes(ax, grid_axis="both")
    _finalize_plot(fig, plt, output_path)
    return PlotStatus(output_path.name, "generated")


def _plot_context_budget(plt: Any, output_path: Path, payloads: Mapping[str, Any]) -> PlotStatus:
    rows = _artifact_results(payloads.get("context_budget_results"))
    if not rows:
        return PlotStatus(output_path.name, "skipped", "missing context_budget_results.json")
    ordered = sorted(rows, key=lambda row: _coerce_float(row.get("estimated_token_cost")))
    x_values = [_coerce_float(row.get("estimated_token_cost")) for row in ordered]
    y_values = [_coerce_float(row.get("expected_success_proxy")) for row in ordered]
    if all(math.isnan(value) for value in x_values) or all(math.isnan(value) for value in y_values):
        return PlotStatus(output_path.name, "skipped", "context-budget trade-off values unavailable")

    fig, ax = plt.subplots(figsize=(8.0, 4.9))
    for row, x_value, y_value in zip(ordered, x_values, y_values):
        mode = str(row.get("mode", ""))
        color = _series_color(mode)
        ax.scatter(x_value, y_value, s=84, color=color, edgecolor="white", linewidth=1.2, zorder=3)
        _safe_annotate(
            ax,
            _display_name(mode),
            (x_value, y_value),
            xytext=_annotation_offset(mode),
            textcoords="offset points",
            fontsize=9,
            color=color,
        )
    ax.set_title("Context-budget trade-off across memory modes")
    ax.set_xlabel("Estimated token cost")
    ax.set_ylabel("Expected success proxy")
    _style_axes(ax, grid_axis="both")
    _finalize_plot(fig, plt, output_path)
    return PlotStatus(output_path.name, "generated")


def _write_stage_report(report_path: Path, figures_dir: Path, statuses: Sequence[PlotStatus], *, matplotlib_status: str) -> None:
    generated = [status.figure_name for status in statuses if status.status == "generated"]
    skipped = [status for status in statuses if status.status != "generated"]
    lines = [
        "# Stage 16 — Paper Report and Plot Synthesis",
        "",
        f"Status: {matplotlib_status}.",
        f"Figures directory: `{figures_dir}`.",
        "",
        "Expected PNG outputs:",
        "- `feedback_adaptation_curve.png`",
        "- `risk_coverage_curve.png`",
        "- `algorithm_comparison_reward.png`",
        "- `algorithm_comparison_false_positive.png`",
        "- `regret_proxy_vs_oracle.png`",
        "- `ablation_barplot.png`",
        "- `reward_sensitivity_fp_penalty.png`",
        "- `context_budget_tradeoff.png`",
        "",
        "Per-figure status:",
    ]
    for status in statuses:
        reason = f" — {status.reason}" if status.reason else ""
        lines.append(f"- `{status.figure_name}`: {status.status}{reason}")
    lines.extend(
        [
            "",
            f"Generated figures: {', '.join(generated) if generated else 'none' }.",
            f"Skipped figures: {', '.join(status.figure_name for status in skipped) if skipped else 'none' }.",
            "",
            "Commands:",
            "```bash",
            ".venv/bin/python experiments/generate_paper_report.py --output-dir reports/paper",
            ".venv/bin/python experiments/plot_paper_results.py --output-dir reports/paper",
            "```",
            "",
            "Skip policy: missing matplotlib or missing input artifacts should be reported here instead of raising an exception.",
            "",
        ]
    )
    ensure_dir(report_path.parent)
    report_path.write_text("\n".join(lines), encoding="utf-8")


def plot_paper_results(
    results_dir: str | Path = DEFAULT_RESULTS_DIR,
    figures_dir: str | Path | None = None,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    base_dir = Path(results_dir)
    figure_dir = Path(figures_dir) if figures_dir is not None else base_dir / DEFAULT_FIGURES_DIRNAME
    report = Path(report_path) if report_path is not None else base_dir / DEFAULT_REPORT_NAME
    payloads = _load_inputs(base_dir)
    status_builders = [
        lambda plt, path: _plot_feedback_adaptation(plt, path, payloads),
        lambda plt, path: _plot_risk_coverage(plt, path, payloads),
        lambda plt, path: _plot_algorithm_metric(
            plt,
            path,
            payloads,
            metric="cumulative_reward",
            title="Algorithm comparison: cumulative reward",
            xlabel="Cumulative reward",
        ),
        lambda plt, path: _plot_algorithm_metric(
            plt,
            path,
            payloads,
            metric="false_positive_rate",
            title="Algorithm comparison: false-positive rate",
            xlabel="False-positive rate",
            percent=True,
        ),
        lambda plt, path: _plot_bandit_regret(plt, path, payloads),
        lambda plt, path: _plot_ablation(plt, path, payloads),
        lambda plt, path: _plot_reward_sensitivity(plt, path, payloads),
        lambda plt, path: _plot_context_budget(plt, path, payloads),
    ]
    filenames = [
        "feedback_adaptation_curve.png",
        "risk_coverage_curve.png",
        "algorithm_comparison_reward.png",
        "algorithm_comparison_false_positive.png",
        "regret_proxy_vs_oracle.png",
        "ablation_barplot.png",
        "reward_sensitivity_fp_penalty.png",
        "context_budget_tradeoff.png",
    ]
    statuses: list[PlotStatus]
    try:
        plt = _import_pyplot()
    except ModuleNotFoundError as exc:
        statuses = [PlotStatus(name, "skipped", f"matplotlib unavailable: {exc}") for name in filenames]
        _write_stage_report(report, figure_dir, statuses, matplotlib_status="matplotlib unavailable")
        return {"statuses": [asdict(status) for status in statuses], "report_path": str(report)}

    ensure_dir(figure_dir)
    statuses = []
    for filename, builder in zip(filenames, status_builders):
        statuses.append(builder(plt, figure_dir / filename))
    _write_stage_report(report, figure_dir, statuses, matplotlib_status="plots attempted")
    return {"statuses": [asdict(status) for status in statuses], "report_path": str(report), "figures_dir": str(figure_dir)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate PNG plots for paper experiment artifacts.")
    parser.add_argument("--results-dir", default=str(DEFAULT_RESULTS_DIR), help="Directory containing paper result artifacts.")
    parser.add_argument("--output-dir", default="", help="Alias for --results-dir used by paper-stage prompts.")
    parser.add_argument("--figures-dir", default="", help="Optional explicit figures directory.")
    parser.add_argument("--report", default="", help="Optional explicit stage report path.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    figures_dir = str(args.figures_dir).strip() or None
    report = str(args.report).strip() or None
    results_dir = str(args.output_dir).strip() or str(args.results_dir)
    result = plot_paper_results(results_dir, figures_dir, report)
    print(f"Wrote plot report to {result['report_path']}")
    for status in result["statuses"]:
        reason = f" ({status['reason']})" if status.get("reason") else ""
        print(f"- {status['figure_name']}: {status['status']}{reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
