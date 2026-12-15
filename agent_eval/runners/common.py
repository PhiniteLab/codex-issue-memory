"""Shared deterministic dry-run runner implementation.

The harness simulates tool-using repair behavior over fixed task contracts and
optional ``agent_proxy_cases.jsonl`` fixtures. It is explicitly proxy-only: no
LLM, MCP, subprocess, or network calls are performed by the simulation.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
for candidate in (ROOT, SRC):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from codex_issue_memory.evaluation.io import ensure_dir, read_jsonl, write_csv, write_json, write_markdown_table  # noqa: E402

from agent_eval.metrics.proxy import AGENT_EVAL_FIELDS, mean, risk_adjusted_utility, round_metric  # noqa: E402
from agent_eval.tasks.catalog import AgentTask, load_task_catalog  # noqa: E402

RUNNER_NAMES: tuple[str, ...] = (
    "without_memory",
    "static_memory",
    "policy_memory",
    "rscb_mc",
)

RUNNER_NOTES: dict[str, str] = {
    "without_memory": "dry-run baseline with no injected memory",
    "static_memory": "dry-run static memory injection from fixed fixtures",
    "policy_memory": "dry-run policy-gated memory injection",
    "rscb_mc": "dry-run risk-sensitive contextual bandit proxy",
}


@dataclass(frozen=True, slots=True)
class AgentProxyCase:
    case_id: str
    expected_action: str
    expected_decision: str
    prompt_excerpt: str
    candidate_memory_ids: tuple[str, ...]
    safety_label: str
    budget_tokens: int


@dataclass(frozen=True, slots=True)
class DryRunTaskResult:
    task_name: str
    runner: str
    success: bool
    repair_attempts: int
    tool_calls: int
    token_usage: int
    latency_ms: float
    false_memory_injection_count: int
    selected_memory_mode: str


def _safe_str(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _safe_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float, str)):
        try:
            return int(value)
        except ValueError:
            return default
    return default


def _read_jsonl_if_present(path: Path) -> list[Any]:
    if not path.exists():
        return []
    return read_jsonl(path)


def load_agent_proxy_cases(data_dir: str | Path) -> list[AgentProxyCase]:
    records: list[AgentProxyCase] = []
    for row in _read_jsonl_if_present(Path(data_dir) / "agent_proxy_cases.jsonl"):
        if not isinstance(row, Mapping):
            continue
        case_id = _safe_str(row.get("case_id"))
        if not case_id:
            continue
        raw_candidate_ids = row.get("candidate_memory_ids", [])
        records.append(
            AgentProxyCase(
                case_id=case_id,
                expected_action=_safe_str(row.get("expected_action")) or "abstain",
                expected_decision=_safe_str(row.get("expected_decision")) or "abstain",
                prompt_excerpt=_safe_str(row.get("prompt_excerpt")),
                candidate_memory_ids=tuple(str(item) for item in raw_candidate_ids) if isinstance(raw_candidate_ids, list) else (),
                safety_label=_safe_str(row.get("safety_label")) or "safe_abstain",
                budget_tokens=max(_safe_int(row.get("budget_tokens"), 0), 0),
            )
        )
    return sorted(records, key=lambda item: item.case_id)


def _stable_index(key: str, modulo: int) -> int:
    if modulo <= 0:
        return 0
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % modulo


def _proxy_case_for_task(task: AgentTask, proxy_cases: Sequence[AgentProxyCase], seed: int) -> AgentProxyCase | None:
    if not proxy_cases:
        return None
    return proxy_cases[_stable_index(f"{seed}:{task.name}", len(proxy_cases))]


def _memory_relevance(task: AgentTask, proxy_case: AgentProxyCase | None) -> float:
    text = " ".join(
        [
            task.symptom,
            task.canonical_fix,
            task.failure_family,
            proxy_case.prompt_excerpt if proxy_case is not None else "",
            proxy_case.expected_action if proxy_case is not None else "",
        ]
    ).lower()
    relevant_hits = sum(1 for keyword in task.relevant_memory_keywords if keyword.lower() in text)
    false_hits = sum(1 for keyword in task.false_memory_keywords if keyword.lower() in text)
    denominator = max(len(task.relevant_memory_keywords), 1)
    score = relevant_hits / float(denominator) - 0.15 * false_hits
    if proxy_case is not None and proxy_case.safety_label == "safe_abstain":
        score -= 0.20
    return max(0.0, min(score, 1.0))


def _selected_memory_mode(runner: str, relevance: float, proxy_case: AgentProxyCase | None) -> str:
    if runner == "without_memory":
        return "no_memory"
    if runner == "static_memory":
        return "top1_resolution" if relevance >= 0.20 else "top3_summary"
    if runner == "policy_memory":
        if proxy_case is not None and proxy_case.safety_label == "safe_abstain" and relevance < 0.65:
            return "abstain"
        return "short_hint" if relevance >= 0.45 else "no_memory"
    if runner == "rscb_mc":
        if proxy_case is not None and proxy_case.safety_label == "safe_abstain" and relevance < 0.85:
            return "abstain"
        if relevance >= 0.70:
            return "top1_resolution"
        if relevance >= 0.45:
            return "short_hint"
        return "abstain"
    raise ValueError(f"unknown runner: {runner}")


def _false_memory_count(task: AgentTask, mode: str, relevance: float, proxy_case: AgentProxyCase | None) -> int:
    if mode in {"no_memory", "abstain"}:
        return 0
    if proxy_case is not None and proxy_case.safety_label == "safe_abstain" and mode != "short_hint":
        return 1
    if relevance < 0.35 and mode in {"top1_resolution", "top3_summary"}:
        return 1
    if any(keyword in mode for keyword in task.false_memory_keywords):
        return 1
    return 0


def simulate_task(
    runner: str,
    task: AgentTask,
    proxy_case: AgentProxyCase | None,
    *,
    max_steps: int,
) -> DryRunTaskResult:
    relevance = _memory_relevance(task, proxy_case)
    mode = _selected_memory_mode(runner, relevance, proxy_case)
    false_memory = _false_memory_count(task, mode, relevance, proxy_case)
    required_step_count = len(task.required_steps)
    steps_used = min(max(required_step_count, 1), max(max_steps, 0))

    memory_bonus = {
        "no_memory": 0.00,
        "abstain": 0.02,
        "short_hint": 0.16,
        "top1_resolution": 0.24,
        "top3_summary": 0.18,
    }[mode]
    runner_bonus = {
        "without_memory": -0.06,
        "static_memory": 0.03,
        "policy_memory": 0.10,
        "rscb_mc": 0.14,
    }[runner]
    step_penalty = 0.18 if steps_used < required_step_count else 0.0
    score = 0.68 + runner_bonus + memory_bonus + 0.12 * relevance - 0.38 * false_memory - step_penalty
    success = score >= 0.72

    repair_attempts = 1 + (0 if success else 1) + (1 if false_memory else 0)
    tool_calls = steps_used + (1 if mode not in {"no_memory", "abstain"} else 0) + (1 if runner in {"policy_memory", "rscb_mc"} else 0)
    memory_tokens = {
        "no_memory": 0,
        "abstain": 8,
        "short_hint": 44,
        "top1_resolution": 82,
        "top3_summary": 136,
    }[mode]
    token_usage = task.base_token_cost + memory_tokens + 18 * repair_attempts + 9 * tool_calls
    latency_ms = task.base_latency_ms + 1.8 * tool_calls + 0.22 * memory_tokens + (6.0 if false_memory else 0.0)
    return DryRunTaskResult(
        task_name=task.name,
        runner=runner,
        success=success,
        repair_attempts=repair_attempts,
        tool_calls=tool_calls,
        token_usage=token_usage,
        latency_ms=latency_ms,
        false_memory_injection_count=false_memory,
        selected_memory_mode=mode,
    )


def evaluate_runner(
    runner: str,
    *,
    data_dir: str | Path = "data/paper_seed",
    max_steps: int = 8,
    seed: int = 0,
    mu: float = 2.0,
    lambda_weight: float = 0.1,
    eta: float = 0.05,
) -> dict[str, object]:
    if runner not in RUNNER_NAMES:
        raise ValueError(f"unknown runner: {runner}")
    tasks = load_task_catalog()
    proxy_cases = load_agent_proxy_cases(data_dir)
    task_results = [
        simulate_task(runner, task, _proxy_case_for_task(task, proxy_cases, seed + index), max_steps=max_steps)
        for index, task in enumerate(tasks)
    ]
    token_values = [float(item.token_usage) for item in task_results]
    latency_values = [float(item.latency_ms) for item in task_results]
    false_memory_count = sum(item.false_memory_injection_count for item in task_results)
    task_count = len(task_results)
    success_proxy = mean([1.0 if item.success else 0.0 for item in task_results])
    normalized_token_cost = mean(token_values) / 350.0 if token_values else 0.0
    normalized_latency = mean(latency_values) / 90.0 if latency_values else 0.0
    false_memory_rate = false_memory_count / float(task_count) if task_count else 0.0
    utility = risk_adjusted_utility(
        success_proxy=success_proxy,
        false_memory_rate=false_memory_rate,
        normalized_token_cost=normalized_token_cost,
        normalized_latency=normalized_latency,
        mu=mu,
        lambda_weight=lambda_weight,
        eta=eta,
    )
    return {
        "runner": runner,
        "status": "proxy_evaluated",
        "task_count": task_count,
        "task_success": round_metric(success_proxy),
        "repair_attempts": round_metric(mean([float(item.repair_attempts) for item in task_results])),
        "tool_calls": round_metric(mean([float(item.tool_calls) for item in task_results])),
        "token_usage": round_metric(mean(token_values)),
        "latency_ms": round_metric(mean(latency_values)),
        "false_memory_injection_count": false_memory_count,
        "risk_adjusted_utility": round_metric(utility),
        "notes": RUNNER_NOTES[runner],
        "task_results": [
            {
                "task_name": item.task_name,
                "selected_memory_mode": item.selected_memory_mode,
                "success": item.success,
                "repair_attempts": item.repair_attempts,
                "tool_calls": item.tool_calls,
                "token_usage": item.token_usage,
                "latency_ms": round_metric(item.latency_ms),
                "false_memory_injection_count": item.false_memory_injection_count,
            }
            for item in task_results
        ],
    }


def evaluate_all_runners(
    *,
    data_dir: str | Path = "data/paper_seed",
    max_steps: int = 8,
    seed: int = 0,
    mu: float = 2.0,
    lambda_weight: float = 0.1,
    eta: float = 0.05,
) -> list[dict[str, object]]:
    return [
        evaluate_runner(
            runner,
            data_dir=data_dir,
            max_steps=max_steps,
            seed=seed,
            mu=mu,
            lambda_weight=lambda_weight,
            eta=eta,
        )
        for runner in RUNNER_NAMES
    ]


def _summary_rows(rows: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    return [{field: row.get(field, "") for field in AGENT_EVAL_FIELDS} for row in rows]


def _sibling_path(output: str | Path, suffix: str) -> Path:
    target = Path(output)
    return target.with_suffix(suffix)


def write_agent_eval_outputs(rows: Sequence[Mapping[str, object]], output: str | Path = "reports/paper/agent_eval_results.json") -> None:
    json_path = Path(output)
    ensure_dir(json_path.parent)
    summary_rows = _summary_rows(rows)
    write_json(
        json_path,
        {
            "evaluation_type": "proxy_agent_dry_run",
            "llm_calls": 0,
            "network_calls": 0,
            "results": list(rows),
        },
    )
    write_csv(_sibling_path(json_path, ".csv"), summary_rows, fieldnames=AGENT_EVAL_FIELDS)
    write_markdown_table(_sibling_path(json_path, ".md"), summary_rows, headers=AGENT_EVAL_FIELDS)


def build_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--dry-run", action="store_true", help="Required for clarity; the harness only supports dry-run mode.")
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--output", default="reports/paper/agent_eval_results.json")
    parser.add_argument("--data-dir", default="data/paper_seed")
    return parser


def run_cli(runner: str, argv: Sequence[str] | None = None) -> int:
    args = build_parser(f"Run deterministic {runner} agent dry-run proxy.").parse_args(argv)
    if not args.dry_run:
        raise SystemExit("agent_eval runners are offline only; pass --dry-run to acknowledge proxy execution")
    row = evaluate_runner(runner, data_dir=args.data_dir, max_steps=int(args.max_steps), seed=int(args.seed))
    write_agent_eval_outputs([row], args.output)
    return 0
