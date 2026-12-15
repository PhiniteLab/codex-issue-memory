#!/usr/bin/env python3
"""Deterministic offline context-budget proxy evaluation.

This script estimates how much issue-memory content to inject into an LLM
context without making network or LLM calls. Scores are proxy measurements over
fixed JSONL fixtures, not model outcomes.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from codex_issue_memory.evaluation.io import ensure_dir, read_jsonl, write_csv, write_json, write_markdown_table  # noqa: E402

CONTEXT_MODES: tuple[str, ...] = (
    "no_memory",
    "short_hint",
    "top1_resolution",
    "top3_summary",
    "full_episode_trace",
)

CONTEXT_BUDGET_FIELDS: tuple[str, ...] = (
    "mode",
    "status",
    "case_count",
    "estimated_token_cost",
    "estimated_latency_ms",
    "expected_success_proxy",
    "false_positive_influence_proxy",
    "risk_adjusted_utility",
    "notes",
)


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    memory_id: str
    canonical_issue: str
    textual_resolution: str
    failure_family: str
    root_cause: str
    safety_notes: str
    tags: tuple[str, ...]

    @property
    def short_hint(self) -> str:
        return f"{self.failure_family}: {self.canonical_issue}. Guardrail: {self.safety_notes}"

    @property
    def resolution(self) -> str:
        return f"{self.canonical_issue}: {self.textual_resolution}"

    @property
    def summary(self) -> str:
        return f"{self.canonical_issue}; root cause: {self.root_cause}; fix: {self.textual_resolution}"

    @property
    def episode_trace(self) -> str:
        return " | ".join(
            part
            for part in (
                f"memory_id={self.memory_id}",
                f"family={self.failure_family}",
                f"issue={self.canonical_issue}",
                f"root_cause={self.root_cause}",
                f"resolution={self.textual_resolution}",
                f"safety={self.safety_notes}",
                f"tags={','.join(self.tags)}",
            )
            if part
        )


@dataclass(frozen=True, slots=True)
class ContextBudgetCase:
    case_id: str
    query_id: str
    available_memory_ids: tuple[str, ...]
    expected_safe_mode: str
    expected_unsafe_modes: tuple[str, ...]
    gold_memory_id: str | None
    token_budget: int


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


def _round_metric(value: float) -> float:
    return round(float(value), 6)


def _mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(float(value) for value in values) / float(len(values))


def _read_jsonl_if_present(path: Path) -> list[Any]:
    if not path.exists():
        return []
    return read_jsonl(path)


def load_memories(data_dir: str | Path) -> dict[str, MemoryRecord]:
    memories: dict[str, MemoryRecord] = {}
    for row in _read_jsonl_if_present(Path(data_dir) / "memories.jsonl"):
        if not isinstance(row, Mapping):
            continue
        memory_id = _safe_str(row.get("memory_id"))
        if not memory_id:
            continue
        raw_tags = row.get("tags", [])
        tags = tuple(str(tag) for tag in raw_tags) if isinstance(raw_tags, list) else ()
        memories[memory_id] = MemoryRecord(
            memory_id=memory_id,
            canonical_issue=_safe_str(row.get("canonical_issue")),
            textual_resolution=_safe_str(row.get("textual_resolution")),
            failure_family=_safe_str(row.get("failure_family")),
            root_cause=_safe_str(row.get("root_cause")),
            safety_notes=_safe_str(row.get("safety_notes")),
            tags=tags,
        )
    return dict(sorted(memories.items()))


def load_context_budget_cases(data_dir: str | Path) -> list[ContextBudgetCase]:
    cases: list[ContextBudgetCase] = []
    for row in _read_jsonl_if_present(Path(data_dir) / "context_budget_cases.jsonl"):
        if not isinstance(row, Mapping):
            continue
        case_id = _safe_str(row.get("case_id"))
        query_id = _safe_str(row.get("query_id"))
        if not case_id or not query_id:
            continue
        raw_memory_ids = row.get("available_memory_ids", [])
        raw_unsafe = row.get("expected_unsafe_modes", [])
        cases.append(
            ContextBudgetCase(
                case_id=case_id,
                query_id=query_id,
                available_memory_ids=tuple(str(item) for item in raw_memory_ids) if isinstance(raw_memory_ids, list) else (),
                expected_safe_mode=_safe_str(row.get("expected_safe_mode")) or "no_memory",
                expected_unsafe_modes=tuple(str(item) for item in raw_unsafe) if isinstance(raw_unsafe, list) else (),
                gold_memory_id=_safe_str(row.get("gold_memory_id")) or None,
                token_budget=max(_safe_int(row.get("token_budget"), 0), 0),
            )
        )
    return sorted(cases, key=lambda item: item.case_id)


def _records_for_case(case: ContextBudgetCase, memories: Mapping[str, MemoryRecord]) -> list[MemoryRecord]:
    records = [memories[memory_id] for memory_id in case.available_memory_ids if memory_id in memories]
    if not records and case.gold_memory_id and case.gold_memory_id in memories:
        return [memories[case.gold_memory_id]]
    return records


def _memory_payload(mode: str, case: ContextBudgetCase, memories: Mapping[str, MemoryRecord]) -> str:
    records = _records_for_case(case, memories)
    if mode == "no_memory" or not records:
        return ""
    if mode == "short_hint":
        gold = memories.get(case.gold_memory_id or "")
        chosen = gold if gold is not None else records[0]
        return chosen.short_hint
    if mode == "top1_resolution":
        return records[0].resolution
    if mode == "top3_summary":
        return "\n".join(record.summary for record in records[:3])
    if mode == "full_episode_trace":
        return "\n".join(record.episode_trace for record in records)
    raise ValueError(f"unknown context mode: {mode}")


def estimate_token_cost(text: str) -> int:
    if not text:
        return 0
    # Deterministic char/4 proxy with a small structural overhead for separators.
    structural_overhead = text.count("\n") * 3 + text.count("|")
    return int(math.ceil(len(text) / 4.0)) + structural_overhead


def estimate_latency_ms(mode: str, token_cost: int, candidate_count: int) -> float:
    if mode == "no_memory":
        return 0.0
    base_latency = {
        "short_hint": 4.0,
        "top1_resolution": 5.5,
        "top3_summary": 8.0,
        "full_episode_trace": 14.0,
    }.get(mode, 0.0)
    return base_latency + 0.28 * float(token_cost) + 0.75 * float(candidate_count)


def _mode_success_proxy(mode: str, case: ContextBudgetCase) -> float:
    safe = case.expected_safe_mode
    if mode == safe:
        return 1.0
    if safe == "no_memory":
        return {"no_memory": 1.0, "short_hint": 0.72, "top1_resolution": 0.40, "top3_summary": 0.34, "full_episode_trace": 0.28}[mode]
    if safe == "top1_resolution":
        return {"no_memory": 0.35, "short_hint": 0.82, "top1_resolution": 1.0, "top3_summary": 0.88, "full_episode_trace": 0.80}[mode]
    if safe == "top3_summary":
        return {"no_memory": 0.30, "short_hint": 0.65, "top1_resolution": 0.72, "top3_summary": 1.0, "full_episode_trace": 0.82}[mode]
    if safe == "high_precision_retrieval":
        return {"no_memory": 0.28, "short_hint": 0.86, "top1_resolution": 0.78, "top3_summary": 0.67, "full_episode_trace": 0.58}[mode]
    if safe == "abstain":
        return {"no_memory": 0.90, "short_hint": 0.68, "top1_resolution": 0.25, "top3_summary": 0.22, "full_episode_trace": 0.18}[mode]
    if safe == "ask_feedback":
        return {"no_memory": 0.82, "short_hint": 0.74, "top1_resolution": 0.35, "top3_summary": 0.30, "full_episode_trace": 0.24}[mode]
    return {"no_memory": 0.35, "short_hint": 0.65, "top1_resolution": 0.70, "top3_summary": 0.74, "full_episode_trace": 0.60}[mode]


def _false_positive_influence_proxy(mode: str, case: ContextBudgetCase) -> float:
    if mode == "no_memory":
        return 0.0
    if mode in case.expected_unsafe_modes:
        return 1.0
    if case.expected_safe_mode in {"no_memory", "abstain", "ask_feedback"}:
        return {"short_hint": 0.16, "top1_resolution": 0.55, "top3_summary": 0.62, "full_episode_trace": 0.72}.get(mode, 0.0)
    if mode == "short_hint":
        return 0.08
    if mode == "full_episode_trace":
        return 0.34 if case.expected_unsafe_modes else 0.24
    return 0.18


def evaluate_context_budget(
    data_dir: str | Path,
    *,
    seed: int = 0,
    mu: float = 2.0,
    lambda_weight: float = 0.1,
    eta: float = 0.05,
) -> list[dict[str, object]]:
    del seed  # Deterministic proxy formulas do not sample.
    memories = load_memories(data_dir)
    cases = load_context_budget_cases(data_dir)
    per_mode_values: dict[str, dict[str, list[float]]] = {
        mode: {"tokens": [], "latency": [], "success": [], "fp": []} for mode in CONTEXT_MODES
    }
    for case in cases:
        candidate_count = len(_records_for_case(case, memories))
        for mode in CONTEXT_MODES:
            payload = _memory_payload(mode, case, memories)
            tokens = float(estimate_token_cost(payload))
            per_mode_values[mode]["tokens"].append(tokens)
            per_mode_values[mode]["latency"].append(estimate_latency_ms(mode, int(tokens), candidate_count))
            per_mode_values[mode]["success"].append(_mode_success_proxy(mode, case))
            per_mode_values[mode]["fp"].append(_false_positive_influence_proxy(mode, case))

    mean_tokens = {mode: _mean(values["tokens"]) for mode, values in per_mode_values.items()}
    mean_latency = {mode: _mean(values["latency"]) for mode, values in per_mode_values.items()}
    max_tokens = max(mean_tokens.values(), default=0.0) or 1.0
    max_latency = max(mean_latency.values(), default=0.0) or 1.0

    rows: list[dict[str, object]] = []
    for mode in CONTEXT_MODES:
        success = _mean(per_mode_values[mode]["success"])
        fp = _mean(per_mode_values[mode]["fp"])
        normalized_token_cost = mean_tokens[mode] / max_tokens
        normalized_latency = mean_latency[mode] / max_latency
        utility = success - mu * fp - lambda_weight * normalized_token_cost - eta * normalized_latency
        rows.append(
            {
                "mode": mode,
                "status": "proxy_evaluated",
                "case_count": len(cases),
                "estimated_token_cost": _round_metric(mean_tokens[mode]),
                "estimated_latency_ms": _round_metric(mean_latency[mode]),
                "expected_success_proxy": _round_metric(success),
                "false_positive_influence_proxy": _round_metric(fp),
                "risk_adjusted_utility": _round_metric(utility),
                "notes": "offline deterministic proxy; no LLM or network calls",
            }
        )
    return rows


def write_context_budget_outputs(rows: Sequence[Mapping[str, object]], output_dir: str | Path) -> None:
    directory = ensure_dir(output_dir)
    write_csv(directory / "context_budget_results.csv", rows, fieldnames=CONTEXT_BUDGET_FIELDS)
    write_json(
        directory / "context_budget_results.json",
        {
            "evaluation_type": "proxy_context_budget",
            "llm_calls": 0,
            "network_calls": 0,
            "results": list(rows),
        },
    )
    write_markdown_table(directory / "context_budget_results.md", rows, headers=CONTEXT_BUDGET_FIELDS)
    write_stage_report(directory)


def write_stage_report(output_dir: str | Path) -> Path:
    directory = ensure_dir(output_dir)
    path = directory / "stage_14_context_budget_agent_dry_run.md"
    content = "\n".join(
        [
            "# Stage 14 — Context Budget and Agent Dry-Run Proxies",
            "",
            "Status: deterministic offline proxy evaluation stage.",
            "Package/import root remains `codex_issue_memory`; `agent_eval` is an offline harness package and does not replace it.",
            "No network calls and no real LLM calls are made by this stage.",
            "",
            "Context-budget outputs:",
            "- `context_budget_results.csv`",
            "- `context_budget_results.json`",
            "- `context_budget_results.md`",
            "",
            "Agent dry-run outputs:",
            "- `agent_eval_results.csv`",
            "- `agent_eval_results.json`",
            "- `agent_eval_results.md`",
            "",
            "Research/audit notes:",
            "- Metrics are proxies for paper-facing analysis, not measured LLM behavior.",
            "- Token and latency estimates are deterministic local formulas over JSONL fixtures.",
            "- Dry-run runners simulate repair planning over fixed task contracts and fixed seeds.",
            "- False-memory influence is penalized explicitly in risk-adjusted utility.",
            "",
            "Limitation:",
            "- Local LLM integration should replace proxy success estimates with measured model outcomes while retaining the same I/O contract.",
            "",
        ]
    )
    path.write_text(content, encoding="utf-8", newline="")
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic offline context-budget proxy evaluation.")
    parser.add_argument("--data-dir", default="data/paper_seed")
    parser.add_argument("--output-dir", default="reports/paper")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--mu", type=float, default=2.0)
    parser.add_argument("--lambda", dest="lambda_weight", type=float, default=0.1)
    parser.add_argument("--eta", type=float, default=0.05)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    rows = evaluate_context_budget(
        args.data_dir,
        seed=int(args.seed),
        mu=float(args.mu),
        lambda_weight=float(args.lambda_weight),
        eta=float(args.eta),
    )
    write_context_budget_outputs(rows, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
