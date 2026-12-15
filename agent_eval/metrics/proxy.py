"""Deterministic proxy metrics for the offline agent harness."""

from __future__ import annotations

from collections.abc import Sequence

AGENT_EVAL_FIELDS: tuple[str, ...] = (
    "runner",
    "status",
    "task_count",
    "task_success",
    "repair_attempts",
    "tool_calls",
    "token_usage",
    "latency_ms",
    "false_memory_injection_count",
    "risk_adjusted_utility",
    "notes",
)


def mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(float(value) for value in values) / float(len(values))


def round_metric(value: float) -> float:
    return round(float(value), 6)


def risk_adjusted_utility(
    *,
    success_proxy: float,
    false_memory_rate: float,
    normalized_token_cost: float,
    normalized_latency: float,
    mu: float = 2.0,
    lambda_weight: float = 0.1,
    eta: float = 0.05,
) -> float:
    """Return proxy utility with false-memory, token, and latency penalties."""

    return success_proxy - mu * false_memory_rate - lambda_weight * normalized_token_cost - eta * normalized_latency
