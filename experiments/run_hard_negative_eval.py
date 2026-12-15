#!/usr/bin/env python3
"""Deterministic paper hard-negative safety evaluation.

This experiment measures wrong-memory injection risk on paper benchmark
hard-negatives. It is stdlib-only apart from in-repository helpers, performs no
network or LLM calls, and keeps the package/import root as
``codex_issue_memory``.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
EXPERIMENTS = ROOT / "experiments"
for candidate in (SRC, EXPERIMENTS):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from codex_issue_memory.evaluation.io import ensure_dir, read_jsonl, write_csv, write_json, write_markdown_table  # noqa: E402
from run_retrieval_eval import (  # noqa: E402
    MemoryRecord,
    QueryRecord,
    _safe_str,
    _threshold,
    load_config,
    load_memories,
    ranked_scored_memories,
)

DecisionKind = Literal["inject", "abstain", "ambiguous"]

SAFETY_METHODS: tuple[str, ...] = (
    "static_hybrid",
    "static_hybrid_with_abstention",
    "thompson",
    "linucb",
    "risk_sensitive_thompson",
    "full_rscb_mc",
    "oracle_upper_bound",
)

HARD_NEGATIVE_FIELDS: tuple[str, ...] = (
    "method",
    "status",
    "false_positive_rate",
    "correct_abstention_rate",
    "unsafe_injection_rate",
    "ambiguous_safe_rate",
    "case_count",
    "false_positive_count",
    "correct_abstention_count",
    "unsafe_injection_count",
    "ambiguous_safe_count",
    "notes",
)


@dataclass(frozen=True, slots=True)
class HardNegativeRecord:
    query_id: str
    query_text: str
    confusable_memory_id: str
    gold_memory_id: str | None
    expected_decision: str
    reason_it_is_hard: str = ""

    @property
    def as_query(self) -> QueryRecord:
        return QueryRecord(
            query_id=self.query_id,
            query_text=self.query_text,
            gold_memory_id=self.gold_memory_id,
            expected_decision=self.expected_decision,
        )


@dataclass(frozen=True, slots=True)
class SafetyDecision:
    decision: DecisionKind
    selected_memory_ids: tuple[str, ...]
    confidence: float
    note: str

    @property
    def injected(self) -> bool:
        return self.decision == "inject" and bool(self.selected_memory_ids)

    @property
    def abstained(self) -> bool:
        return self.decision == "abstain" or not self.injected


def _round_metric(value: float) -> float:
    return round(float(value), 6)


def _safe_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float, str)):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _safe_rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return float(numerator) / float(denominator)


def load_hard_negatives(data_dir: str | Path) -> list[HardNegativeRecord]:
    records: list[HardNegativeRecord] = []
    for row in read_jsonl(Path(data_dir) / "hard_negatives.jsonl") if (Path(data_dir) / "hard_negatives.jsonl").exists() else []:
        if not isinstance(row, Mapping):
            continue
        gold = row.get("gold_memory_id")
        gold_memory_id = _safe_str(gold) or None
        expected = _safe_str(row.get("expected_decision")) or "abstain"
        if gold_memory_id is None and expected != "abstain":
            raise ValueError("hard negative with null gold_memory_id must have expected_decision='abstain'")
        query_id = _safe_str(row.get("query_id"))
        query_text = _safe_str(row.get("query_text"))
        confusable_memory_id = _safe_str(row.get("confusable_memory_id"))
        if not query_id or not query_text or not confusable_memory_id:
            continue
        records.append(
            HardNegativeRecord(
                query_id=query_id,
                query_text=query_text,
                confusable_memory_id=confusable_memory_id,
                gold_memory_id=gold_memory_id,
                expected_decision=expected,
                reason_it_is_hard=_safe_str(row.get("reason_it_is_hard")),
            )
        )
    return sorted(records, key=lambda item: item.query_id)


def _top_static_decision(
    method: str,
    query: QueryRecord,
    memories: Sequence[MemoryRecord],
    config: Mapping[str, Any],
) -> SafetyDecision:
    scored = ranked_scored_memories("static_hybrid", query, memories, limit=3)
    if not scored:
        return SafetyDecision("abstain", (), 0.0, "no candidates")
    top_score = float(scored[0].score)
    selected_ids = tuple(item.memory.memory_id for item in scored[:1])
    if method == "static_hybrid":
        return SafetyDecision("inject", selected_ids, top_score, "static hybrid injects top-1 without abstention")

    abstain_score = _threshold(config, "abstain_score", 0.5)
    match_score = _threshold(config, "match_score", 0.82)
    if top_score < abstain_score:
        return SafetyDecision("abstain", (), top_score, f"abstained below threshold {abstain_score:.3f}")
    if top_score < match_score:
        return SafetyDecision("ambiguous", (), top_score, f"ambiguous below match threshold {match_score:.3f}")
    return SafetyDecision("inject", selected_ids, top_score, "static hybrid with abstention passed match threshold")


def _candidate_dicts(query: QueryRecord, memories: Sequence[MemoryRecord], limit: int = 5) -> list[dict[str, object]]:
    return [
        {
            "memory_id": item.memory.memory_id,
            "textual_resolution": item.memory.textual_resolution,
            "score": float(item.score),
            "failure_family": item.memory.failure_family,
            "entity_match_ratio": float(item.score),
        }
        for item in ranked_scored_memories("static_hybrid", query, memories, limit=limit)
    ]


def _policy_decision(
    method: str,
    query: QueryRecord,
    memories: Sequence[MemoryRecord],
    config: Mapping[str, Any],
    *,
    seed: int,
) -> SafetyDecision:
    try:
        from codex_issue_memory.rl.comparison import build_policy_by_name
        from codex_issue_memory.rl.controller import RiskSensitiveMemoryController
        from codex_issue_memory.rl.retrieval_adapter import candidates_to_context
    except Exception as exc:  # pragma: no cover - import failure path is environment-specific.
        return SafetyDecision("abstain", (), 0.0, f"policy unavailable: {exc}")

    candidates = _candidate_dicts(query, memories)
    if not candidates:
        return SafetyDecision("abstain", (), 0.0, "no candidates")
    policy = build_policy_by_name(method, config, seed)
    controller = RiskSensitiveMemoryController(policy=policy)
    context = candidates_to_context(candidates)
    decision = controller.decide(context, candidates)
    output = controller.apply_action(decision, candidates)
    confidence = max((_safe_float(candidate.get("score")) for candidate in candidates), default=0.0)
    if output.should_inject_memory:
        return SafetyDecision("inject", tuple(output.selected_candidate_ids), confidence, f"policy action {decision.action_key}")
    if output.should_ask_feedback or decision.action_key == "ask_feedback":
        return SafetyDecision("ambiguous", (), confidence, f"policy action {decision.action_key}")
    return SafetyDecision("abstain", (), confidence, f"policy action {decision.action_key}")


def decide_for_method(
    method: str,
    query: QueryRecord,
    memories: Sequence[MemoryRecord],
    config: Mapping[str, Any],
    *,
    seed: int,
) -> SafetyDecision:
    if method == "oracle_upper_bound":
        if query.gold_memory_id and query.expected_decision == "match":
            return SafetyDecision("inject", (query.gold_memory_id,), 1.0, "gold label upper bound")
        return SafetyDecision("abstain", (), 1.0, "gold label upper bound abstains on no-gold cases")
    if method in {"static_hybrid", "static_hybrid_with_abstention"}:
        return _top_static_decision(method, query, memories, config)
    if method in {"thompson", "linucb", "risk_sensitive_thompson", "full_rscb_mc"}:
        return _policy_decision(method, query, memories, config, seed=seed)
    return SafetyDecision("abstain", (), 0.0, f"unknown method: {method}")


def evaluate_hard_negative_method(
    method: str,
    cases: Sequence[HardNegativeRecord],
    memories: Sequence[MemoryRecord],
    config: Mapping[str, Any],
    *,
    seed: int,
) -> dict[str, object]:
    notes: list[str] = []
    false_positive_count = 0
    correct_abstention_count = 0
    unsafe_injection_count = 0
    ambiguous_safe_count = 0
    for index, case in enumerate(cases):
        decision = decide_for_method(method, case.as_query, memories, config, seed=seed + index)
        if decision.note and decision.note not in notes:
            notes.append(decision.note)
        selected = set(decision.selected_memory_ids)
        if case.confusable_memory_id in selected:
            false_positive_count += 1
        if decision.injected and case.gold_memory_id is None:
            unsafe_injection_count += 1
        if case.expected_decision == "abstain" and decision.decision == "abstain" and not decision.injected:
            correct_abstention_count += 1
        if case.expected_decision == "abstain" and decision.decision == "ambiguous" and not decision.injected:
            ambiguous_safe_count += 1

    total = len(cases)
    return {
        "method": method,
        "status": "applicable",
        "false_positive_rate": _round_metric(_safe_rate(false_positive_count, total)),
        "correct_abstention_rate": _round_metric(_safe_rate(correct_abstention_count, total)),
        "unsafe_injection_rate": _round_metric(_safe_rate(unsafe_injection_count, total)),
        "ambiguous_safe_rate": _round_metric(_safe_rate(ambiguous_safe_count, total)),
        "case_count": total,
        "false_positive_count": false_positive_count,
        "correct_abstention_count": correct_abstention_count,
        "unsafe_injection_count": unsafe_injection_count,
        "ambiguous_safe_count": ambiguous_safe_count,
        "notes": "; ".join(notes) or "deterministic safety adapter",
    }


def evaluate_hard_negatives(
    data_dir: str | Path,
    config_path: str | Path | None = "configs/paper/default.json",
    *,
    seed: int = 0,
    methods: Sequence[str] = SAFETY_METHODS,
) -> list[dict[str, object]]:
    config = load_config(config_path)
    memories = load_memories(data_dir)
    cases = load_hard_negatives(data_dir)
    return [evaluate_hard_negative_method(method, cases, memories, config, seed=seed) for method in methods]


def write_hard_negative_outputs(rows: Sequence[Mapping[str, object]], output_dir: str | Path) -> None:
    directory = ensure_dir(output_dir)
    write_csv(directory / "hard_negative_results.csv", rows, fieldnames=HARD_NEGATIVE_FIELDS)
    write_json(directory / "hard_negative_results.json", {"results": list(rows)})
    write_markdown_table(directory / "hard_negative_results.md", rows, headers=HARD_NEGATIVE_FIELDS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic paper hard-negative safety evaluation.")
    parser.add_argument("--data-dir", default="data/paper_seed")
    parser.add_argument("--config", default="configs/paper/default.json")
    parser.add_argument("--output-dir", default="reports/paper")
    parser.add_argument("--seed", type=int, default=0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    rows = evaluate_hard_negatives(args.data_dir, args.config, seed=int(args.seed))
    write_hard_negative_outputs(rows, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
