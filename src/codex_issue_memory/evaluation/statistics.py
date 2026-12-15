"""Deterministic statistics helpers for paper experiments.

The helpers intentionally use only the Python standard library so paper tables can
be regenerated in constrained CI or offline research environments. Bootstrap
sampling uses ``random.Random(seed)`` and is therefore deterministic for a fixed
input order and seed.
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from typing import TypedDict


class MeanCISummary(TypedDict):
    """Structured mean and confidence interval summary."""

    n: int
    mean: float
    ci_low: float
    ci_high: float
    confidence: float
    n_resamples: int


SeedMetricSummaries = dict[str, MeanCISummary]


def _coerce_values(values: Sequence[float]) -> list[float]:
    return [float(value) for value in values]


def _validate_bootstrap_args(n_resamples: int, confidence: float) -> None:
    if n_resamples < 0:
        raise ValueError("n_resamples must be non-negative")
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between 0 and 1")


def _mean(values: Sequence[float]) -> float:
    if not values:
        return math.nan
    return math.fsum(values) / len(values)


def _percentile(sorted_values: Sequence[float], quantile: float) -> float:
    """Return a linearly interpolated percentile for ``quantile`` in [0, 1]."""

    if not sorted_values:
        return math.nan
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = quantile * (len(sorted_values) - 1)
    lower_index = int(math.floor(position))
    upper_index = int(math.ceil(position))
    if lower_index == upper_index:
        return float(sorted_values[lower_index])
    fraction = position - lower_index
    lower = float(sorted_values[lower_index])
    upper = float(sorted_values[upper_index])
    return lower + (upper - lower) * fraction


def bootstrap_mean_ci(
    values: Sequence[float],
    n_resamples: int = 1000,
    confidence: float = 0.95,
    seed: int = 0,
) -> tuple[float, float, float]:
    """Return ``(mean, ci_low, ci_high)`` for a bootstrap mean interval.

    Empty input is handled safely by returning ``(nan, nan, nan)``. A single
    input value has a degenerate interval at that value. ``n_resamples=0`` is
    accepted for tests and also returns a degenerate interval at the empirical
    mean for non-empty input.
    """

    _validate_bootstrap_args(n_resamples, confidence)
    sample = _coerce_values(values)
    mean_value = _mean(sample)
    if not sample:
        return mean_value, math.nan, math.nan
    if len(sample) == 1 or n_resamples == 0:
        return mean_value, mean_value, mean_value

    rng = random.Random(seed)
    n = len(sample)
    resampled_means = sorted(
        math.fsum(sample[rng.randrange(n)] for _ in range(n)) / n
        for _ in range(n_resamples)
    )
    tail = (1.0 - confidence) / 2.0
    return (
        mean_value,
        _percentile(resampled_means, tail),
        _percentile(resampled_means, 1.0 - tail),
    )


def paired_bootstrap_diff_ci(
    values_a: Sequence[float],
    values_b: Sequence[float],
    n_resamples: int = 1000,
    confidence: float = 0.95,
    seed: int = 0,
) -> tuple[float, float, float]:
    """Return a deterministic bootstrap CI for paired mean difference ``a - b``."""

    if len(values_a) != len(values_b):
        raise ValueError("paired bootstrap inputs must have the same length")
    diffs = [float(a) - float(b) for a, b in zip(values_a, values_b)]
    return bootstrap_mean_ci(
        diffs,
        n_resamples=n_resamples,
        confidence=confidence,
        seed=seed,
    )


def summarize_mean_ci(
    values: Sequence[float],
    n_resamples: int = 1000,
    confidence: float = 0.95,
    seed: int = 0,
) -> MeanCISummary:
    """Return a dictionary summary for table/report generation."""

    mean, low, high = bootstrap_mean_ci(
        values,
        n_resamples=n_resamples,
        confidence=confidence,
        seed=seed,
    )
    return {
        "n": len(values),
        "mean": mean,
        "ci_low": low,
        "ci_high": high,
        "confidence": confidence,
        "n_resamples": n_resamples,
    }


def format_mean_ci(mean: float, low: float, high: float, precision: int = 3) -> str:
    """Format a mean and confidence interval for compact paper tables."""

    if any(math.isnan(float(value)) for value in (mean, low, high)):
        return "nan [nan, nan]"
    return f"{mean:.{precision}f} [{low:.{precision}f}, {high:.{precision}f}]"


def aggregate_seed_metrics(
    seed_metrics: Sequence[Mapping[str, float]],
    *,
    metric_names: Sequence[str] | None = None,
    n_resamples: int = 1000,
    confidence: float = 0.95,
    seed: int = 0,
) -> SeedMetricSummaries:
    """Aggregate per-seed metric dictionaries into mean/CI summaries by metric."""

    if metric_names is None:
        ordered_metric_names = sorted({key for metrics in seed_metrics for key in metrics})
    else:
        ordered_metric_names = [str(name) for name in metric_names]

    summaries: SeedMetricSummaries = {}
    for index, metric_name in enumerate(ordered_metric_names):
        values = [float(metrics[metric_name]) for metrics in seed_metrics if metric_name in metrics]
        summaries[metric_name] = summarize_mean_ci(
            values,
            n_resamples=n_resamples,
            confidence=confidence,
            seed=seed + index,
        )
    return summaries


__all__ = [
    "MeanCISummary",
    "SeedMetricSummaries",
    "aggregate_seed_metrics",
    "bootstrap_mean_ci",
    "format_mean_ci",
    "paired_bootstrap_diff_ci",
    "summarize_mean_ci",
]
