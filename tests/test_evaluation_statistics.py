from __future__ import annotations

import math

import pytest

from codex_issue_memory.evaluation.statistics import (
    aggregate_seed_metrics,
    bootstrap_mean_ci,
    format_mean_ci,
    paired_bootstrap_diff_ci,
    summarize_mean_ci,
)


def test_bootstrap_mean_ci_is_deterministic_and_bounds_mean() -> None:
    values = [1.0, 2.0, 3.0, 4.0]

    first = bootstrap_mean_ci(values, n_resamples=200, seed=7)
    second = bootstrap_mean_ci(values, n_resamples=200, seed=7)

    assert first == second
    mean, low, high = first
    assert mean == pytest.approx(2.5)
    assert low <= mean <= high


def test_bootstrap_mean_ci_handles_empty_and_single_value() -> None:
    mean, low, high = bootstrap_mean_ci([], n_resamples=10, seed=0)
    assert math.isnan(mean)
    assert math.isnan(low)
    assert math.isnan(high)

    assert bootstrap_mean_ci([3.25], n_resamples=10, seed=0) == (3.25, 3.25, 3.25)
    assert bootstrap_mean_ci([1.0, 3.0], n_resamples=0, seed=0) == (2.0, 2.0, 2.0)


def test_paired_bootstrap_diff_ci_uses_paired_differences() -> None:
    mean, low, high = paired_bootstrap_diff_ci(
        [0.8, 0.9, 1.0],
        [0.5, 0.6, 0.7],
        n_resamples=100,
        seed=11,
    )

    assert mean == pytest.approx(0.3)
    assert low == pytest.approx(0.3)
    assert high == pytest.approx(0.3)


def test_paired_bootstrap_diff_ci_rejects_length_mismatch() -> None:
    with pytest.raises(ValueError, match="same length"):
        paired_bootstrap_diff_ci([1.0], [1.0, 2.0], n_resamples=10)


def test_summarize_and_format_mean_ci() -> None:
    summary = summarize_mean_ci([0.0, 1.0], n_resamples=50, confidence=0.9, seed=3)

    assert summary["n"] == 2
    assert summary["confidence"] == 0.9
    assert summary["n_resamples"] == 50
    assert format_mean_ci(summary["mean"], summary["ci_low"], summary["ci_high"]).startswith("0.500 [")
    assert format_mean_ci(math.nan, math.nan, math.nan) == "nan [nan, nan]"
    assert format_mean_ci(0.5, 0.25, 0.75, precision=2) == "0.50 [0.25, 0.75]"


def test_aggregate_seed_metrics_is_deterministic_and_empty_safe() -> None:
    seed_metrics = [
        {"average_reward": 1.0, "false_positive_rate": 0.2},
        {"average_reward": 3.0, "false_positive_rate": 0.0},
        {"average_reward": 5.0, "false_positive_rate": 0.4},
    ]

    first = aggregate_seed_metrics(seed_metrics, n_resamples=100, seed=13)
    second = aggregate_seed_metrics(seed_metrics, n_resamples=100, seed=13)

    assert first == second
    assert first["average_reward"]["n"] == 3
    assert first["average_reward"]["mean"] == pytest.approx(3.0)
    assert first["false_positive_rate"]["mean"] == pytest.approx(0.2)
    assert aggregate_seed_metrics([], metric_names=["average_reward"]) == {"average_reward": summarize_mean_ci([])}
