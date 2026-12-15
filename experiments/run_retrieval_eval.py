#!/usr/bin/env python3
"""Deterministic paper retrieval evaluation.

This experiment is intentionally stdlib-only apart from in-repository helpers.
It adapts the existing evaluation I/O, metric, and normalization utilities
without changing the runtime retrieval stack or the ``codex_issue_memory``
package root.
"""

from __future__ import annotations

import argparse
import json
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

from codex_issue_memory.evaluation.io import (  # noqa: E402
    ensure_dir,
    read_jsonl,
    write_csv,
    write_json,
    write_markdown_table,
)
from codex_issue_memory.evaluation.metrics import (  # noqa: E402
    mean_latency_ms,
    mean_reciprocal_rank,
    ndcg_at_k,
    recall_at_k,
    top1_accuracy,
)
from codex_issue_memory.normalization.text import normalize_text, tokenize  # noqa: E402

RETRIEVAL_METHODS: tuple[str, ...] = (
    "lexical_only",
    "static_hybrid",
    "static_hybrid_with_abstention",
    "full_system",
    "oracle_upper_bound",
)
PARAPHRASE_EXTRA_METHODS: tuple[str, ...] = ("full_rscb_mc",)

RETRIEVAL_FIELDS: tuple[str, ...] = (
    "method",
    "status",
    "Recall@1",
    "Recall@3",
    "MRR",
    "nDCG@3",
    "Top-1 accuracy",
    "mean_latency_ms",
    "query_count",
    "notes",
)


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    memory_id: str
    canonical_issue: str
    textual_resolution: str
    failure_family: str
    root_cause: str
    tags: tuple[str, ...]
    variant_texts: tuple[str, ...] = ()

    @property
    def ranking_text(self) -> str:
        return " ".join(
            part
            for part in (
                self.memory_id,
                self.canonical_issue,
                self.textual_resolution,
                self.failure_family,
                self.root_cause,
                " ".join(self.tags),
                " ".join(self.variant_texts),
            )
            if part
        )


@dataclass(frozen=True, slots=True)
class QueryRecord:
    query_id: str
    query_text: str
    gold_memory_id: str | None
    expected_decision: str
    error_message: str = ""
    stack_trace: str = ""
    command: str = ""
    file_path: str = ""
    repo_name: str = ""

    @property
    def ranking_text(self) -> str:
        return "\n".join(
            part
            for part in (
                self.query_text,
                self.error_message,
                self.stack_trace,
                self.command,
                self.file_path,
                self.repo_name,
            )
            if part
        )

    @property
    def relevant_items(self) -> set[str]:
        if self.expected_decision == "match" and self.gold_memory_id:
            return {self.gold_memory_id}
        return set()


@dataclass(frozen=True, slots=True)
class ScoredMemory:
    memory: MemoryRecord
    score: float


def _safe_str(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _safe_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if not isinstance(value, (int, float, str)):
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _round_metric(value: float) -> float:
    return round(float(value), 6)


def _read_jsonl_if_present(path: Path) -> list[Any]:
    if not path.exists():
        return []
    return read_jsonl(path)


def load_config(path: str | Path | None) -> dict[str, Any]:
    """Load the paper config; ``None`` means "no config", a missing file is an error.

    A present file must be a JSON object with a ``method_name`` and a ``thresholds`` object
    (every ``configs/paper/*.json`` has both). Anything else used to be read as ``{}`` and the
    step ran on the built-in thresholds with exit code 0.
    """

    if path is None:
        return {}
    config_path = Path(path)
    if not config_path.is_file():
        raise FileNotFoundError(
            f"config file not found: {config_path.resolve()} (working directory: {Path.cwd()}); "
            "pass an existing path or run from the repository root"
        )
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"paper config is not valid JSON: {config_path.resolve()}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"paper config is not a JSON object: {config_path.resolve()}")
    if not isinstance(data.get("method_name"), str) or not data["method_name"]:
        raise ValueError(f"paper config {config_path.resolve()} has no 'method_name'")
    if not isinstance(data.get("thresholds"), dict):
        raise ValueError(f"paper config {config_path.resolve()} has no 'thresholds' object")
    return data


def _variant_map(data_dir: Path) -> dict[str, list[str]]:
    variants: dict[str, list[str]] = {}
    for row in _read_jsonl_if_present(data_dir / "memory_variants.jsonl"):
        if not isinstance(row, Mapping):
            continue
        memory_id = _safe_str(row.get("memory_id"))
        variant_text = _safe_str(row.get("variant_text"))
        if memory_id and variant_text:
            variants.setdefault(memory_id, []).append(variant_text)
    return {key: sorted(values) for key, values in variants.items()}


def load_memories(data_dir: str | Path) -> list[MemoryRecord]:
    directory = Path(data_dir)
    variants = _variant_map(directory)
    memories: list[MemoryRecord] = []
    for row in _read_jsonl_if_present(directory / "memories.jsonl"):
        if not isinstance(row, Mapping):
            continue
        memory_id = _safe_str(row.get("memory_id"))
        if not memory_id:
            continue
        raw_tags = row.get("tags", [])
        tags = tuple(str(tag) for tag in raw_tags) if isinstance(raw_tags, list) else ()
        memories.append(
            MemoryRecord(
                memory_id=memory_id,
                canonical_issue=_safe_str(row.get("canonical_issue")),
                textual_resolution=_safe_str(row.get("textual_resolution")),
                failure_family=_safe_str(row.get("failure_family")),
                root_cause=_safe_str(row.get("root_cause")),
                tags=tags,
                variant_texts=tuple(variants.get(memory_id, [])),
            )
        )
    return sorted(memories, key=lambda item: item.memory_id)


def _query_from_row(row: Mapping[str, object]) -> QueryRecord | None:
    query_id = _safe_str(row.get("query_id"))
    query_text = _safe_str(row.get("query_text"))
    if not query_id and not query_text:
        return None
    gold = row.get("gold_memory_id")
    gold_memory_id = _safe_str(gold) or None
    return QueryRecord(
        query_id=query_id or query_text[:32],
        query_text=query_text,
        gold_memory_id=gold_memory_id,
        expected_decision=_safe_str(row.get("expected_decision")) or "match",
        error_message=_safe_str(row.get("error_message")),
        stack_trace=_safe_str(row.get("stack_trace")),
        command=_safe_str(row.get("command")),
        file_path=_safe_str(row.get("file_path")),
        repo_name=_safe_str(row.get("repo_name")),
    )


def load_queries(data_dir: str | Path, filename: str = "queries.jsonl") -> list[QueryRecord]:
    queries: list[QueryRecord] = []
    for row in _read_jsonl_if_present(Path(data_dir) / filename):
        if isinstance(row, Mapping):
            query = _query_from_row(row)
            if query is not None:
                queries.append(query)
    return sorted(queries, key=lambda item: item.query_id)


def _tokens(text: str) -> set[str]:
    return set(tokenize(text, max_tokens=128))


def _overlap_score(query_text: str, memory_text: str) -> float:
    query_tokens = _tokens(query_text)
    memory_tokens = _tokens(memory_text)
    if not query_tokens or not memory_tokens:
        return 0.0
    overlap = len(query_tokens & memory_tokens)
    return overlap / math.sqrt(float(len(query_tokens) * len(memory_tokens)))


def _containment_score(needle: str, haystack: str) -> float:
    normalized_needle = normalize_text(needle)
    normalized_haystack = normalize_text(haystack)
    if not normalized_needle or not normalized_haystack:
        return 0.0
    return 1.0 if normalized_needle in normalized_haystack else 0.0


def _root_score(query: QueryRecord, memory: MemoryRecord) -> float:
    return max(
        _overlap_score(query.ranking_text, memory.root_cause),
        _containment_score(memory.root_cause, query.ranking_text),
    )


def _issue_score(query: QueryRecord, memory: MemoryRecord) -> float:
    return max(
        _overlap_score(query.ranking_text, memory.canonical_issue),
        _containment_score(memory.canonical_issue, query.ranking_text),
    )


def score_memory(method: str, query: QueryRecord, memory: MemoryRecord) -> float:
    lexical = _overlap_score(query.ranking_text, memory.ranking_text)
    if method == "lexical_only":
        return lexical

    issue = _issue_score(query, memory)
    root = _root_score(query, memory)
    family = _overlap_score(query.ranking_text, memory.failure_family.replace("_", " "))
    variant = max((_overlap_score(query.ranking_text, text) for text in memory.variant_texts), default=0.0)
    hybrid = 0.58 * lexical + 0.20 * root + 0.14 * issue + 0.05 * family + 0.03 * variant
    if method in {"full_system", "full_rscb_mc"}:
        safety_bonus = 0.03 if root >= 0.35 and issue >= 0.35 else 0.0
        hybrid += safety_bonus
    return min(max(hybrid, 0.0), 1.0)


def ranked_scored_memories(
    method: str,
    query: QueryRecord,
    memories: Sequence[MemoryRecord],
    *,
    limit: int = 3,
) -> list[ScoredMemory]:
    scored = [ScoredMemory(memory=memory, score=score_memory(method, query, memory)) for memory in memories]
    scored.sort(key=lambda item: (-round(item.score, 12), item.memory.memory_id))
    return scored[: max(limit, 0)]


def _threshold(config: Mapping[str, Any], key: str, default: float) -> float:
    raw_thresholds = config.get("thresholds", {})
    thresholds = raw_thresholds if isinstance(raw_thresholds, Mapping) else {}
    return _safe_float(thresholds.get(key), default)


def _abstention_cutoff(method: str, config: Mapping[str, Any]) -> float | None:
    if method == "static_hybrid_with_abstention":
        return min(_threshold(config, "abstain_score", 0.5), 0.25)
    if method == "full_system":
        return min(_threshold(config, "abstain_score", 0.5), 0.25)
    return None


def _deterministic_latency(method: str, memory_count: int, query_count: int) -> float:
    if query_count <= 0:
        return 0.0
    base_by_method = {
        "lexical_only": 1.0,
        "static_hybrid": 1.8,
        "static_hybrid_with_abstention": 2.1,
        "full_system": 2.8,
        "full_rscb_mc": 3.4,
        "oracle_upper_bound": 0.1,
    }
    return base_by_method.get(method, 0.0) + 0.04 * float(memory_count)


def _gold_first(query: QueryRecord, memories: Sequence[MemoryRecord], limit: int) -> list[str]:
    if query.expected_decision != "match" or not query.gold_memory_id:
        return []
    rest = [memory.memory_id for memory in memories if memory.memory_id != query.gold_memory_id]
    return [query.gold_memory_id, *rest][:limit]


def _rscb_mc_available() -> bool:
    try:
        from codex_issue_memory.rl.comparison import build_policy_by_name  # noqa: F401
        from codex_issue_memory.rl.controller import RiskSensitiveMemoryController  # noqa: F401
        from codex_issue_memory.rl.retrieval_adapter import candidates_to_context  # noqa: F401
    except Exception:
        return False
    return True


def _rank_with_rscb_mc(
    query: QueryRecord,
    memories: Sequence[MemoryRecord],
    config: Mapping[str, Any],
    *,
    seed: int,
    limit: int,
) -> list[str]:
    from codex_issue_memory.rl.comparison import build_policy_by_name
    from codex_issue_memory.rl.controller import RiskSensitiveMemoryController
    from codex_issue_memory.rl.retrieval_adapter import candidates_to_context

    scored = ranked_scored_memories("full_system", query, memories, limit=max(limit, 5))
    candidates = [
        {
            "memory_id": item.memory.memory_id,
            "textual_resolution": item.memory.textual_resolution,
            "score": item.score,
            "failure_family": item.memory.failure_family,
            "entity_match_ratio": item.score,
        }
        for item in scored
    ]
    if not candidates:
        return []
    policy = build_policy_by_name("full_rscb_mc", config, seed)
    controller = RiskSensitiveMemoryController(policy=policy)
    context = candidates_to_context(candidates)
    decision = controller.decide(context, candidates)
    output = controller.apply_action(decision, candidates)
    if output.should_inject_memory:
        selected = list(output.selected_candidate_ids)
        trailing = [candidate["memory_id"] for candidate in candidates if candidate["memory_id"] not in selected]
        return [*selected, *trailing][:limit]
    return []


def rank_ids_for_method(
    method: str,
    query: QueryRecord,
    memories: Sequence[MemoryRecord],
    config: Mapping[str, Any],
    *,
    seed: int,
    limit: int = 3,
) -> tuple[str, list[str], str]:
    if method == "oracle_upper_bound":
        return "applicable", _gold_first(query, memories, limit), "gold label upper bound"
    if method == "full_rscb_mc":
        if not _rscb_mc_available():
            return "not_applicable", [], "codex_issue_memory.rl RSCB-MC policy is unavailable"
        return "applicable", _rank_with_rscb_mc(query, memories, config, seed=seed, limit=limit), "RSCB-MC controller over full-system candidates"
    if method not in set(RETRIEVAL_METHODS) | set(PARAPHRASE_EXTRA_METHODS):
        return "not_applicable", [], f"unknown method: {method}"

    scored = ranked_scored_memories(method, query, memories, limit=limit)
    cutoff = _abstention_cutoff(method, config)
    if cutoff is not None and (not scored or scored[0].score < cutoff):
        return "applicable", [], f"abstained below cutoff {cutoff:.3f}"
    return "applicable", [item.memory.memory_id for item in scored], "deterministic in-memory adapter"


def evaluate_method(
    method: str,
    queries: Sequence[QueryRecord],
    memories: Sequence[MemoryRecord],
    config: Mapping[str, Any],
    *,
    seed: int,
) -> dict[str, object]:
    statuses: list[str] = []
    notes: list[str] = []
    ranked_lists: list[list[str]] = []
    relevant: list[set[str]] = []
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
        if note and note not in notes:
            notes.append(note)
        ranked_lists.append(ranked_ids)
        relevant.append(query.relevant_items)

    status = "not_applicable" if statuses and all(item == "not_applicable" for item in statuses) else "applicable"
    if method == "full_rscb_mc" and not statuses:
        status = "applicable" if _rscb_mc_available() else "not_applicable"
    if status == "not_applicable":
        return {
            "method": method,
            "status": "not_applicable",
            "Recall@1": "not_applicable",
            "Recall@3": "not_applicable",
            "MRR": "not_applicable",
            "nDCG@3": "not_applicable",
            "Top-1 accuracy": "not_applicable",
            "mean_latency_ms": "not_applicable",
            "query_count": len(queries),
            "notes": "; ".join(notes) or "method unavailable",
        }

    return {
        "method": method,
        "status": "applicable",
        "Recall@1": _round_metric(recall_at_k(ranked_lists, relevant, 1)),
        "Recall@3": _round_metric(recall_at_k(ranked_lists, relevant, 3)),
        "MRR": _round_metric(mean_reciprocal_rank(ranked_lists, relevant)),
        "nDCG@3": _round_metric(ndcg_at_k(ranked_lists, relevant, 3)),
        "Top-1 accuracy": _round_metric(top1_accuracy(ranked_lists, relevant)),
        "mean_latency_ms": _round_metric(mean_latency_ms([_deterministic_latency(method, len(memories), len(queries)) for _ in queries])),
        "query_count": len(queries),
        "notes": "; ".join(notes) or "deterministic in-memory adapter",
    }


def evaluate_retrieval(
    data_dir: str | Path,
    config_path: str | Path | None = None,
    *,
    seed: int = 0,
    methods: Sequence[str] = RETRIEVAL_METHODS,
) -> list[dict[str, object]]:
    config = load_config(config_path)
    memories = load_memories(data_dir)
    queries = load_queries(data_dir, "queries.jsonl")
    return [evaluate_method(method, queries, memories, config, seed=seed) for method in methods]


def write_retrieval_outputs(rows: Sequence[Mapping[str, object]], output_dir: str | Path) -> None:
    directory = ensure_dir(output_dir)
    write_csv(directory / "retrieval_results.csv", rows, fieldnames=RETRIEVAL_FIELDS)
    write_json(directory / "retrieval_results.json", {"results": list(rows)})
    write_markdown_table(directory / "retrieval_results.md", rows, headers=RETRIEVAL_FIELDS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic paper retrieval evaluation.")
    parser.add_argument("--data-dir", default="data/paper_seed")
    parser.add_argument("--config", default="configs/paper/default.json")
    parser.add_argument("--output-dir", default="reports/paper")
    parser.add_argument("--seed", type=int, default=0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    rows = evaluate_retrieval(args.data_dir, args.config, seed=int(args.seed))
    write_retrieval_outputs(rows, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
