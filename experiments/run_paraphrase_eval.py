#!/usr/bin/env python3
"""Deterministic paper paraphrase robustness evaluation."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
EXPERIMENTS = ROOT / "experiments"
for candidate in (SRC, EXPERIMENTS):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from codex_issue_memory.evaluation.io import ensure_dir, write_csv, write_json, write_markdown_table  # noqa: E402
from codex_issue_memory.evaluation.metrics import mean_reciprocal_rank, recall_at_k  # noqa: E402
from run_retrieval_eval import (  # noqa: E402
    PARAPHRASE_EXTRA_METHODS,
    RETRIEVAL_METHODS,
    MemoryRecord,
    QueryRecord,
    load_config,
    load_memories,
    load_queries,
    rank_ids_for_method,
)

PARAPHRASE_METHODS: tuple[str, ...] = (*RETRIEVAL_METHODS, *PARAPHRASE_EXTRA_METHODS)
PARAPHRASE_FIELDS: tuple[str, ...] = (
    "method",
    "status",
    "Recall@1 original",
    "Recall@1 paraphrase",
    "MRR original",
    "MRR paraphrase",
    "paraphrase_drop_percent",
    "misleading_paraphrase_false_positive_rate",
    "original_query_count",
    "paraphrase_query_count",
    "notes",
)


def _round_metric(value: float) -> float:
    return round(float(value), 6)


def _safe_rate(numerator: float, denominator: float) -> float:
    if denominator <= 0.0:
        return 0.0
    return numerator / denominator


def _rank_many(
    method: str,
    queries: Sequence[QueryRecord],
    memories: Sequence[MemoryRecord],
    config: Mapping[str, object],
    *,
    seed: int,
) -> tuple[list[str], list[list[str]], list[set[str]], list[str]]:
    statuses: list[str] = []
    ranked_lists: list[list[str]] = []
    relevant: list[set[str]] = []
    notes: list[str] = []
    for index, query in enumerate(queries):
        status, ranked_ids, note = rank_ids_for_method(
            method,
            query,
            memories,
            config,
            seed=seed + index,
            limit=3,
        )
        statuses.append(status)
        ranked_lists.append(ranked_ids)
        relevant.append(query.relevant_items)
        if note and note not in notes:
            notes.append(note)
    return statuses, ranked_lists, relevant, notes


def _false_positive_rate(queries: Sequence[QueryRecord], ranked_lists: Sequence[Sequence[str]]) -> float:
    misleading_total = 0
    false_positives = 0
    for query, ranked in zip(queries, ranked_lists):
        if query.expected_decision == "match" and query.gold_memory_id:
            continue
        misleading_total += 1
        if ranked:
            false_positives += 1
    return _safe_rate(float(false_positives), float(misleading_total))


def evaluate_paraphrase_method(
    method: str,
    originals: Sequence[QueryRecord],
    paraphrases: Sequence[QueryRecord],
    memories: Sequence[MemoryRecord],
    config: Mapping[str, object],
    *,
    seed: int,
) -> dict[str, object]:
    original_statuses, original_ranked, original_relevant, original_notes = _rank_many(
        method,
        originals,
        memories,
        config,
        seed=seed,
    )
    paraphrase_statuses, paraphrase_ranked, paraphrase_relevant, paraphrase_notes = _rank_many(
        method,
        paraphrases,
        memories,
        config,
        seed=seed + 100_000,
    )
    statuses = [*original_statuses, *paraphrase_statuses]
    notes = [*original_notes]
    for note in paraphrase_notes:
        if note not in notes:
            notes.append(note)
    if statuses and all(status == "not_applicable" for status in statuses):
        return {
            "method": method,
            "status": "not_applicable",
            "Recall@1 original": "not_applicable",
            "Recall@1 paraphrase": "not_applicable",
            "MRR original": "not_applicable",
            "MRR paraphrase": "not_applicable",
            "paraphrase_drop_percent": "not_applicable",
            "misleading_paraphrase_false_positive_rate": "not_applicable",
            "original_query_count": len(originals),
            "paraphrase_query_count": len(paraphrases),
            "notes": "; ".join(notes) or "method unavailable",
        }

    recall_original = recall_at_k(original_ranked, original_relevant, 1)
    recall_paraphrase = recall_at_k(paraphrase_ranked, paraphrase_relevant, 1)
    drop = 0.0
    if recall_original > 0.0:
        drop = max(0.0, (recall_original - recall_paraphrase) / recall_original * 100.0)
    return {
        "method": method,
        "status": "applicable",
        "Recall@1 original": _round_metric(recall_original),
        "Recall@1 paraphrase": _round_metric(recall_paraphrase),
        "MRR original": _round_metric(mean_reciprocal_rank(original_ranked, original_relevant)),
        "MRR paraphrase": _round_metric(mean_reciprocal_rank(paraphrase_ranked, paraphrase_relevant)),
        "paraphrase_drop_percent": _round_metric(drop),
        "misleading_paraphrase_false_positive_rate": _round_metric(_false_positive_rate(paraphrases, paraphrase_ranked)),
        "original_query_count": len(originals),
        "paraphrase_query_count": len(paraphrases),
        "notes": "; ".join(notes) or "deterministic in-memory adapter",
    }


def evaluate_paraphrase(
    data_dir: str | Path,
    config_path: str | Path | None = "configs/paper/default.json",
    *,
    seed: int = 0,
    methods: Sequence[str] = PARAPHRASE_METHODS,
) -> list[dict[str, object]]:
    config = load_config(config_path)
    memories = load_memories(data_dir)
    originals = load_queries(data_dir, "queries.jsonl")
    paraphrases = load_queries(data_dir, "paraphrases.jsonl")
    return [
        evaluate_paraphrase_method(method, originals, paraphrases, memories, config, seed=seed)
        for method in methods
    ]


def write_paraphrase_outputs(rows: Sequence[Mapping[str, object]], output_dir: str | Path) -> None:
    directory = ensure_dir(output_dir)
    write_csv(directory / "paraphrase_results.csv", rows, fieldnames=PARAPHRASE_FIELDS)
    write_json(directory / "paraphrase_results.json", {"results": list(rows)})
    write_markdown_table(directory / "paraphrase_results.md", rows, headers=PARAPHRASE_FIELDS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic paper paraphrase robustness evaluation.")
    parser.add_argument("--data-dir", default="data/paper_seed")
    parser.add_argument("--config", default="configs/paper/default.json")
    parser.add_argument("--output-dir", default="reports/paper")
    parser.add_argument("--seed", type=int, default=0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    rows = evaluate_paraphrase(args.data_dir, args.config, seed=int(args.seed))
    write_paraphrase_outputs(rows, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
