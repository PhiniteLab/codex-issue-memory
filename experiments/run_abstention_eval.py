#!/usr/bin/env python3
"""Deterministic paper abstention-quality evaluation."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
EXPERIMENTS = ROOT / "experiments"
for candidate in (SRC, EXPERIMENTS):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from codex_issue_memory.evaluation.io import ensure_dir, write_csv, write_json, write_markdown_table  # noqa: E402
from codex_issue_memory.evaluation.metrics import (  # noqa: E402
    correct_abstention_rate,
    coverage,
    risk,
    wrong_abstention_rate,
)
from run_hard_negative_eval import SAFETY_METHODS, SafetyDecision, decide_for_method, load_hard_negatives  # noqa: E402
from run_retrieval_eval import MemoryRecord, QueryRecord, load_config, load_memories, load_queries  # noqa: E402

ABSTENTION_FIELDS: tuple[str, ...] = (
    "method",
    "status",
    "coverage",
    "risk",
    "correct_abstention_rate",
    "wrong_abstention_rate",
    "case_count",
    "answered_count",
    "error_count",
    "correct_abstention_count",
    "wrong_abstention_count",
    "risk_coverage_points",
    "notes",
)

RISK_COVERAGE_FIELDS: tuple[str, ...] = (
    "method",
    "threshold",
    "coverage",
    "risk",
    "accepted_count",
    "error_count",
)


@dataclass(frozen=True, slots=True)
class AbstentionCase:
    query: QueryRecord
    expected_answer: bool


@dataclass(frozen=True, slots=True)
class AbstentionObservation:
    case: AbstentionCase
    decision: SafetyDecision

    @property
    def answered(self) -> bool:
        return self.decision.injected

    @property
    def expected_abstain(self) -> bool:
        return not self.case.expected_answer

    @property
    def is_error(self) -> bool:
        if not self.answered:
            return False
        gold = self.case.query.gold_memory_id
        if gold is None:
            return True
        return gold not in self.decision.selected_memory_ids


def _round_metric(value: float) -> float:
    return round(float(value), 6)


def _load_cases(data_dir: str | Path) -> list[AbstentionCase]:
    cases = [AbstentionCase(query=query, expected_answer=True) for query in load_queries(data_dir, "queries.jsonl")]
    cases.extend(AbstentionCase(query=case.as_query, expected_answer=False) for case in load_hard_negatives(data_dir))
    return sorted(cases, key=lambda item: item.query.query_id)


def _observe_method(
    method: str,
    cases: Sequence[AbstentionCase],
    memories: Sequence[MemoryRecord],
    config: Mapping[str, object],
    *,
    seed: int,
) -> tuple[list[AbstentionObservation], list[str]]:
    observations: list[AbstentionObservation] = []
    notes: list[str] = []
    for index, case in enumerate(cases):
        decision = decide_for_method(method, case.query, memories, config, seed=seed + index)
        if decision.note and decision.note not in notes:
            notes.append(decision.note)
        observations.append(AbstentionObservation(case=case, decision=decision))
    return observations, notes


def _risk_coverage_curve(method: str, observations: Sequence[AbstentionObservation]) -> list[dict[str, object]]:
    thresholds = sorted({0.0, 1.0, *(round(float(obs.decision.confidence), 6) for obs in observations)})
    points: list[dict[str, object]] = []
    total = len(observations)
    for threshold in thresholds:
        accepted = [obs for obs in observations if obs.decision.injected and obs.decision.confidence >= threshold]
        errors = [obs for obs in accepted if obs.is_error]
        points.append(
            {
                "method": method,
                "threshold": _round_metric(threshold),
                "coverage": _round_metric(float(len(accepted)) / float(total) if total else 0.0),
                "risk": _round_metric(float(len(errors)) / float(len(accepted)) if accepted else 0.0),
                "accepted_count": len(accepted),
                "error_count": len(errors),
            }
        )
    return points


def evaluate_abstention_method(
    method: str,
    cases: Sequence[AbstentionCase],
    memories: Sequence[MemoryRecord],
    config: Mapping[str, object],
    *,
    seed: int,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    observations, notes = _observe_method(method, cases, memories, config, seed=seed)
    answered_flags = [obs.answered for obs in observations]
    error_flags = [obs.is_error for obs in observations]
    abstained_flags = [not obs.answered for obs in observations]
    expected_abstain_flags = [obs.expected_abstain for obs in observations]
    expected_answer_flags = [obs.case.expected_answer for obs in observations]
    correct_abstentions = sum(1 for obs in observations if (not obs.answered) and obs.expected_abstain)
    wrong_abstentions = sum(1 for obs in observations if (not obs.answered) and obs.case.expected_answer)
    errors = sum(1 for item in error_flags if item)
    answered = sum(1 for item in answered_flags if item)
    points = _risk_coverage_curve(method, observations)
    row = {
        "method": method,
        "status": "applicable",
        "coverage": _round_metric(coverage(answered_flags)),
        "risk": _round_metric(risk(error_flags, answered_flags)),
        "correct_abstention_rate": _round_metric(correct_abstention_rate(abstained_flags, expected_abstain_flags)),
        "wrong_abstention_rate": _round_metric(wrong_abstention_rate(abstained_flags, expected_answer_flags)),
        "case_count": len(observations),
        "answered_count": answered,
        "error_count": errors,
        "correct_abstention_count": correct_abstentions,
        "wrong_abstention_count": wrong_abstentions,
        "risk_coverage_points": len(points),
        "notes": "; ".join(notes) or "deterministic abstention adapter",
    }
    return row, points


def evaluate_abstention(
    data_dir: str | Path,
    config_path: str | Path | None = "configs/paper/default.json",
    *,
    seed: int = 0,
    methods: Sequence[str] = SAFETY_METHODS,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    config = load_config(config_path)
    memories = load_memories(data_dir)
    cases = _load_cases(data_dir)
    rows: list[dict[str, object]] = []
    points: list[dict[str, object]] = []
    for method in methods:
        row, method_points = evaluate_abstention_method(method, cases, memories, config, seed=seed)
        rows.append(row)
        points.extend(method_points)
    return rows, points


def write_abstention_outputs(
    rows: Sequence[Mapping[str, object]],
    risk_coverage_points: Sequence[Mapping[str, object]],
    output_dir: str | Path,
) -> None:
    directory = ensure_dir(output_dir)
    write_csv(directory / "abstention_results.csv", rows, fieldnames=ABSTENTION_FIELDS)
    write_json(directory / "abstention_results.json", {"results": list(rows), "risk_coverage_points": list(risk_coverage_points)})
    write_markdown_table(directory / "abstention_results.md", rows, headers=ABSTENTION_FIELDS)
    write_csv(directory / "risk_coverage_points.csv", risk_coverage_points, fieldnames=RISK_COVERAGE_FIELDS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic paper abstention-quality evaluation.")
    parser.add_argument("--data-dir", default="data/paper_seed")
    parser.add_argument("--config", default="configs/paper/default.json")
    parser.add_argument("--output-dir", default="reports/paper")
    parser.add_argument("--seed", type=int, default=0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    rows, points = evaluate_abstention(args.data_dir, args.config, seed=int(args.seed))
    write_abstention_outputs(rows, points, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
