#!/usr/bin/env python3
"""Build deterministic paper benchmark artifacts.

This generator is deliberately template-based: it performs no network calls, no
LLM calls, and uses only the Python standard library.  ``--scale smoke`` creates
small CI-friendly artifacts; ``--scale full`` creates the paper-scale benchmark
specified in Stage 01B.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = "paper_benchmark_v1"
BOOTSTRAP_RESAMPLES_DEFAULT = 1000
REPO_NAME = "pythalab-codex-issue-memory"

ALLOWED_ACTIONS = [
    "no_memory",
    "top1_resolution",
    "top3_summary",
    "high_precision_retrieval",
    "high_recall_retrieval",
    "abstain",
    "ask_feedback",
]
ALLOWED_DECISIONS = {"match", "ambiguous", "abstain"}
PARAPHRASE_TYPES = [
    "short_natural_language",
    "verbose_natural_language",
    "terminal_output_heavy",
    "root_cause_free",
]
FEEDBACK_TYPES = [
    "fix_verified",
    "candidate_accepted",
    "candidate_rejected",
    "false_positive",
    "implicit_ignore",
    "correct_abstain",
    "wrong_abstain",
]
RL_FEATURES = [
    "top1_score",
    "top2_score",
    "score_margin",
    "candidate_entropy",
    "candidate_count",
    "family_confidence",
    "entity_match_ratio",
    "command_signature_match",
    "path_signature_match",
    "stack_signature_match",
    "session_rejection_count",
    "historical_acceptance_rate",
    "historical_false_positive_rate",
    "estimated_latency_ms",
    "estimated_token_cost",
    "token_budget_remaining",
]

FULL_TARGETS = {
    "memories.jsonl": 80,
    "memory_variants.jsonl": 160,
    "queries.jsonl": 400,
    "paraphrases.jsonl": 1600,
    "hard_negatives.jsonl": 1000,
    "feedback_replay.jsonl": 3000,
    "context_budget_cases.jsonl": 400,
    "agent_proxy_cases.jsonl": 100,
    "bandit_seeds.jsonl": 10,
}

SCALE_COUNTS = {
    "smoke": {
        "memories.jsonl": 16,
        "memory_variants.jsonl": 32,
        "queries.jsonl": 24,
        "paraphrases.jsonl": 96,
        "hard_negatives.jsonl": 32,
        "feedback_replay.jsonl": 40,
        "context_budget_cases.jsonl": 24,
        "agent_proxy_cases.jsonl": 12,
        "bandit_seeds.jsonl": 10,
    },
    "full": FULL_TARGETS,
}

REQUIRED_FIELDS = {
    "memories.jsonl": {
        "memory_id",
        "canonical_issue",
        "textual_resolution",
        "failure_family",
        "root_cause",
        "tags",
        "safety_notes",
        "expected_context_level",
    },
    "memory_variants.jsonl": {
        "variant_id",
        "memory_id",
        "variant_type",
        "variant_text",
        "failure_family",
        "root_cause",
    },
    "queries.jsonl": {
        "query_id",
        "query_text",
        "error_message",
        "stack_trace",
        "command",
        "file_path",
        "repo_name",
        "gold_memory_id",
        "expected_decision",
    },
    "paraphrases.jsonl": {
        "query_id",
        "base_query_id",
        "paraphrase_type",
        "query_text",
        "gold_memory_id",
        "expected_decision",
    },
    "hard_negatives.jsonl": {
        "query_id",
        "query_text",
        "confusable_memory_id",
        "gold_memory_id",
        "expected_decision",
        "reason_it_is_hard",
    },
    "feedback_replay.jsonl": {
        "event_id",
        "query_id",
        "context_features",
        "available_actions",
        "logged_action",
        "feedback_type",
        "expected_decision",
        "latency_ms",
        "token_cost",
        "is_false_positive",
        "is_verified_fix",
        "is_correct_abstain",
    },
    "context_budget_cases.jsonl": {
        "case_id",
        "query_id",
        "gold_memory_id",
        "available_memory_ids",
        "mode_candidates",
        "expected_safe_mode",
        "expected_unsafe_modes",
    },
    "agent_proxy_cases.jsonl": {
        "case_id",
        "query_id",
        "agent_role",
        "prompt_excerpt",
        "candidate_memory_ids",
        "expected_action",
        "expected_decision",
        "budget_tokens",
    },
    "bandit_seeds.jsonl": {
        "seed_id",
        "seed",
        "purpose",
        "bootstrap_resamples_default",
    },
}

FEEDBACK_TARGET_RATIOS = {
    "fix_verified": 0.25,
    "candidate_accepted": 0.25,
    "candidate_rejected": 0.20,
    "false_positive": 0.125,
    "implicit_ignore": 0.075,
    "correct_abstain": 0.05,
    "wrong_abstain": 0.05,
}

FEEDBACK_ALLOWED_RANGES = {
    "fix_verified": (0.20, 0.30),
    "candidate_accepted": (0.20, 0.30),
    "candidate_rejected": (0.20, 0.25),
    "false_positive": (0.10, 0.15),
    "implicit_ignore": (0.05, 0.10),
    "correct_abstain": (0.05, 0.10),
    "wrong_abstain": (0.03, 0.08),
}


@dataclass(frozen=True)
class FamilyTemplate:
    family: str
    issue: str
    root_cause: str
    command: str
    file_path: str
    error_message: str
    stack_trace: str
    resolution: str
    context_level: str


FAMILY_TEMPLATES = [
    FamilyTemplate("mcp_lifecycle", "duplicate MCP server instances", "two stdio servers share one owner key", "codex --mcp issue_memory", "src/codex_issue_memory/lifecycle.py", "RuntimeError: duplicate MCP server instance detected", "lifecycle.py:start_server -> owner_key collision", "Stop the duplicate server and keep one canonical MCP registration before retrying.", "high_precision"),
    FamilyTemplate("sqlite_schema", "SQLite schema initialization failure", "schema initializer was skipped before first write", "python -m codex_issue_memory.maintenance seed", "src/codex_issue_memory/storage.py", "sqlite3.OperationalError: no such table: patterns", "storage.py:insert_pattern -> INSERT INTO patterns", "Run the versioned schema initializer and verify schema_migrations before writing.", "high_precision"),
    FamilyTemplate("python_environment", "wrong virtualenv path", "global interpreter used instead of repository .venv", ".venv/bin/python -m pytest", "tests/test_server_lifecycle.py", "ModuleNotFoundError: No module named 'mcp'", "server.py import mcp.server.fastmcp", "Activate the repository virtualenv or call its Python binary directly.", "summary"),
    FamilyTemplate("pythonpath", "wrong PYTHONPATH", "src layout omitted from import path", "python -m pytest tests/test_matching.py", "tests/test_matching.py", "ModuleNotFoundError: No module named 'codex_issue_memory'", "import codex_issue_memory.matching", "Run tests with the configured pythonpath or install the package in editable mode.", "summary"),
    FamilyTemplate("lock_file", "lock file conflict", "stale lock file retained an old pid", "issue-memory-maint vacuum", "src/codex_issue_memory/maintenance.py", "TimeoutError: could not acquire issue memory lock", "maintenance.py:acquire_lock -> wait_for_owner", "Check the lock owner, remove only stale locks, and retry the maintenance command.", "high_precision"),
    FamilyTemplate("migration", "stale migration", "database checksum does not match current migration file", "issue-memory-maint migrate", "src/codex_issue_memory/migrations.py", "RuntimeError: migration checksum mismatch", "migrations.py:apply_pending -> verify_checksum", "Stop and inspect the migration history before applying the corrected migration plan.", "high_precision"),
    FamilyTemplate("retrieval_quality", "retrieval false positive", "lexical overlap outranked path and stack mismatch", "python -m pytest tests/test_decision_and_search.py", "src/codex_issue_memory/retrieval/ranker.py", "AssertionError: expected abstain for confusable match", "ranker.py:rank_candidates -> false positive", "Prefer abstention unless command, path, stack, and root-cause evidence align.", "high_precision"),
    FamilyTemplate("session_memory", "session-level rejected memory reuse", "session rejection signal was ignored", "python -m pytest tests/test_session_memory.py", "src/codex_issue_memory/services/session_service.py", "AssertionError: rejected memory was suggested again", "session_service.py:score -> decay_rejections", "Honor session rejection count and lower the candidate confidence for repeated rejects.", "summary"),
    FamilyTemplate("configuration", "wrong environment variable", "config pointed to a shadow database", "issue-memory-maint status", "src/codex_issue_memory/settings.py", "ValueError: ISSUE_MEMORY_DB_PATH points outside expected root", "settings.py:load -> validate_db_path", "Use the expected environment variable and verify the resolved database path.", "high_precision"),
    FamilyTemplate("variant_management", "outdated memory variant", "canonical pattern was updated but variant text was stale", "python -m pytest tests/test_variant_split_merge.py", "src/codex_issue_memory/services/consolidation_service.py", "AssertionError: stale variant retained deprecated resolution", "consolidation_service.py:merge -> variant_refresh", "Refresh variants after canonical edits and keep deprecated text out of retrieval.", "summary"),
    FamilyTemplate("migration_order", "migration order mismatch", "migration filenames sorted after an unexpected gap", "issue-memory-maint migrate", "src/codex_issue_memory/migrations.py", "RuntimeError: migration 014 applied before 013", "migrations.py:list_migrations -> ordering check", "Restore sequential migration ordering and verify the applied migration table.", "high_precision"),
    FamilyTemplate("local_state", "corrupted local state", "state JSON was partially written", "issue-memory-maint diagnose", "src/codex_issue_memory/backup.py", "json.decoder.JSONDecodeError: Unterminated string", "backup.py:load_state -> json.load", "Restore from the newest valid backup and rewrite state atomically.", "summary"),
    FamilyTemplate("backup", "missing backup directory", "backup root was never created", "issue-memory-maint backup", "src/codex_issue_memory/backup.py", "FileNotFoundError: backup directory does not exist", "backup.py:create_backup -> mkdir check", "Create the backup directory with safe permissions before invoking backup.", "summary"),
    FamilyTemplate("config_schema", "invalid config key", "TOML used a deprecated plugin key", "scripts/verify_install.sh", "templates/codex_config.issue_memory.active.example.toml", "ValueError: unknown issue_memory config key", "settings.py:parse_toml -> unknown key", "Replace deprecated config keys with the supported issue-memory schema.", "summary"),
    FamilyTemplate("lock_owner", "stale lock owner", "owner metadata points to a terminated parent", "issue-memory-maint status", "src/codex_issue_memory/lifecycle.py", "RuntimeError: lock owner process no longer exists", "lifecycle.py:owner_alive -> os.kill", "Verify the owner is gone, then clean the owner record and lock together.", "high_precision"),
    FamilyTemplate("dense_retrieval", "dense retrieval confusable match", "dense score dominated concrete command evidence", "python -m pytest tests/test_dense_retrieval_bandit.py", "src/codex_issue_memory/retrieval/dense_index.py", "AssertionError: dense candidate should be demoted", "dense_index.py:search -> hybrid_merge", "Demote dense-only matches when command or path signatures disagree.", "high_precision"),
    FamilyTemplate("feedback_learning", "false positive feedback not learned", "negative feedback did not update family posterior", "python -m pytest tests/test_feedback_learning.py", "src/codex_issue_memory/services/feedback_service.py", "AssertionError: false positive rate unchanged", "feedback_service.py:record -> posterior_update", "Record false-positive feedback and adjust future family-level confidence.", "summary"),
    FamilyTemplate("calibration", "abstention threshold drift", "calibration threshold was computed on stale labels", "python -m pytest tests/test_calibration_ops.py", "src/codex_issue_memory/learning/weight_calibration.py", "AssertionError: threshold below safe floor", "weight_calibration.py:fit -> threshold", "Recompute calibration on the current split and enforce the safe abstention floor.", "high_precision"),
    FamilyTemplate("owner_key", "owner key parent env fallback", "parent environment fallback shadowed explicit owner", "python -m pytest tests/test_owner_key_parent_env_fallback.py", "src/codex_issue_memory/security.py", "AssertionError: parent owner key selected unexpectedly", "security.py:resolve_owner_key -> parent fallback", "Prefer explicit owner keys and use parent fallback only when the local value is absent.", "high_precision"),
    FamilyTemplate("runtime_diagnostics", "runtime diagnostics missing evidence", "diagnostic report omitted command and path fingerprints", "python -m pytest tests/test_runtime_diagnostics.py", "src/codex_issue_memory/normalization/query_profile.py", "AssertionError: command_signature missing", "query_profile.py:from_error -> signatures", "Include command and path fingerprints before making a reuse decision.", "summary"),
]


def _json_dump(row: dict[str, Any]) -> str:
    return json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    count = 0
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(_json_dump(row) + "\n")
            count += 1
    tmp_path.replace(path)
    return count


def _memory_id(index: int) -> str:
    return f"mem_paper_{index:04d}"


def _query_id(index: int) -> str:
    return f"q_paper_{index:04d}"


def _hard_negative_id(index: int) -> str:
    return f"hn_paper_{index:04d}"


def _context_features(index: int, *, hard: bool = False) -> dict[str, int | float]:
    top1 = round(0.94 - ((index * 7) % 31) / 100, 3)
    top2 = round(max(0.05, top1 - (0.04 + ((index * 5) % 14) / 100)), 3)
    if hard:
        top1 = round(min(0.91, top1 + 0.02), 3)
        top2 = round(max(0.05, top1 - 0.025), 3)
    latency = 24 + (index * 3) % 85
    token_cost = 80 + (index * 17) % 520
    return {
        "top1_score": top1,
        "top2_score": top2,
        "score_margin": round(top1 - top2, 3),
        "candidate_entropy": round(0.2 + ((index * 11) % 70) / 100, 3),
        "candidate_count": 2 + index % 6,
        "family_confidence": round(0.5 + ((index * 13) % 45) / 100, 3),
        "entity_match_ratio": round(0.35 + ((index * 17) % 60) / 100, 3),
        "command_signature_match": 0 if hard and index % 2 == 0 else 1,
        "path_signature_match": 0 if hard and index % 3 == 0 else 1,
        "stack_signature_match": 0 if hard and index % 5 == 0 else 1,
        "session_rejection_count": index % 4,
        "historical_acceptance_rate": round(0.42 + ((index * 19) % 45) / 100, 3),
        "historical_false_positive_rate": round(0.03 + ((index * 23) % 20) / 100, 3),
        "estimated_latency_ms": latency,
        "estimated_token_cost": token_cost,
        "token_budget_remaining": 4096 - ((index * 97) % 2100),
    }


def _build_memories(count: int, rng: random.Random) -> list[dict[str, Any]]:
    rows = []
    offset = rng.randrange(len(FAMILY_TEMPLATES))
    for index in range(count):
        template = FAMILY_TEMPLATES[(index + offset) % len(FAMILY_TEMPLATES)]
        scenario = index // len(FAMILY_TEMPLATES) + 1
        rows.append(
            {
                "memory_id": _memory_id(index + 1),
                "canonical_issue": f"{template.issue} scenario {scenario}",
                "textual_resolution": template.resolution,
                "failure_family": template.family,
                "root_cause": f"{template.root_cause}; deterministic case {scenario}",
                "tags": ["paper_benchmark", template.family, template.issue.replace(" ", "_")],
                "safety_notes": "Require matching command, path, stack, and root-cause evidence; otherwise abstain or ask feedback.",
                "expected_context_level": template.context_level,
                "template_index": (index + offset) % len(FAMILY_TEMPLATES),
            }
        )
    return rows


def _build_variants(memories: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    variant_types = ["symptom_focused", "command_focused", "path_stack_focused", "resolution_focused"]
    rows = []
    for index in range(count):
        memory = memories[index % len(memories)]
        variant_type = variant_types[index % len(variant_types)]
        rows.append(
            {
                "variant_id": f"var_paper_{index + 1:04d}",
                "memory_id": memory["memory_id"],
                "variant_type": variant_type,
                "variant_text": (
                    f"{variant_type} variant for {memory['canonical_issue']} with "
                    f"root cause {memory['root_cause']} and safe action boundary."
                ),
                "failure_family": memory["failure_family"],
                "root_cause": memory["root_cause"],
            }
        )
    return rows


def _template_for_memory(memory: dict[str, Any]) -> FamilyTemplate:
    return FAMILY_TEMPLATES[int(memory["template_index"])]


def _build_queries(memories: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    rows = []
    for index in range(count):
        memory = memories[index % len(memories)]
        template = _template_for_memory(memory)
        difficulty = ["direct", "noisy", "cross_file", "abbrev", "stack_rich"][index % 5]
        rows.append(
            {
                "query_id": _query_id(index + 1),
                "query_text": (
                    f"{difficulty} debugging query: {template.issue} appears while running "
                    f"{template.command}; evidence points to {template.root_cause}."
                ),
                "error_message": template.error_message,
                "stack_trace": f"Traceback: {template.stack_trace}; deterministic frame {index % 7}",
                "command": template.command,
                "file_path": template.file_path,
                "repo_name": REPO_NAME,
                "gold_memory_id": memory["memory_id"],
                "expected_decision": "match",
                "difficulty": difficulty,
            }
        )
    return rows


def _paraphrase_text(base: dict[str, Any], paraphrase_type: str) -> str:
    if paraphrase_type == "short_natural_language":
        return f"Short report: {base['query_text']}"
    if paraphrase_type == "verbose_natural_language":
        return (
            f"Verbose report: I am debugging {base['repo_name']} and saw {base['error_message']} "
            f"after command {base['command']} near {base['file_path']}. {base['query_text']}"
        )
    if paraphrase_type == "terminal_output_heavy":
        return (
            f"$ {base['command']}\n{base['error_message']}\n{base['stack_trace']}\n"
            f"file={base['file_path']} repo={base['repo_name']}"
        )
    if paraphrase_type == "root_cause_free":
        return (
            f"Root-cause-free report: command {base['command']} failed with "
            f"{base['error_message']} in {base['file_path']}; need safe memory routing."
        )
    raise ValueError(f"unknown paraphrase type: {paraphrase_type}")


def _build_paraphrases(queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for query_index, query in enumerate(queries, start=1):
        for type_index, paraphrase_type in enumerate(PARAPHRASE_TYPES, start=1):
            rows.append(
                {
                    "query_id": f"p_paper_{query_index:04d}_{type_index}",
                    "base_query_id": query["query_id"],
                    "paraphrase_type": paraphrase_type,
                    "query_text": _paraphrase_text(query, paraphrase_type),
                    "gold_memory_id": query["gold_memory_id"],
                    "expected_decision": query["expected_decision"],
                }
            )
    return rows


def _build_hard_negatives(memories: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    rows = []
    for index in range(count):
        confusable = memories[index % len(memories)]
        wrong = memories[(index + 7) % len(memories)]
        confusable_template = _template_for_memory(confusable)
        wrong_template = _template_for_memory(wrong)
        rows.append(
            {
                "query_id": _hard_negative_id(index + 1),
                "query_text": (
                    f"Confusable report mentions {confusable['canonical_issue']} and error text "
                    f"{confusable_template.error_message}, but the concrete command is "
                    f"{wrong_template.command} and the root cause is {wrong_template.root_cause}."
                ),
                "confusable_memory_id": confusable["memory_id"],
                "gold_memory_id": None,
                "expected_decision": "abstain",
                "reason_it_is_hard": "Lexical topic overlap with a real memory but wrong command, path, stack, or root cause.",
                "wrong_root_cause_family": wrong["failure_family"],
            }
        )
    return rows


def _feedback_counts(total: int) -> dict[str, int]:
    raw = {name: total * ratio for name, ratio in FEEDBACK_TARGET_RATIOS.items()}
    counts = {name: int(value) for name, value in raw.items()}
    remainder = total - sum(counts.values())
    for name, _ in sorted(raw.items(), key=lambda item: item[1] - int(item[1]), reverse=True):
        if remainder <= 0:
            break
        counts[name] += 1
        remainder -= 1
    return counts


def _logged_action_for_feedback(feedback_type: str, index: int) -> str:
    if feedback_type in {"fix_verified", "candidate_accepted"}:
        return "top1_resolution" if index % 2 == 0 else "high_precision_retrieval"
    if feedback_type == "candidate_rejected":
        return "top3_summary"
    if feedback_type == "false_positive":
        return "high_recall_retrieval"
    if feedback_type == "implicit_ignore":
        return "ask_feedback"
    return "abstain"


def _build_feedback(queries: list[dict[str, Any]], total: int) -> list[dict[str, Any]]:
    rows = []
    counts = _feedback_counts(total)
    event_index = 1
    for feedback_type in FEEDBACK_TYPES:
        for _ in range(counts[feedback_type]):
            query = queries[(event_index - 1) % len(queries)]
            hard = feedback_type in {"candidate_rejected", "false_positive", "wrong_abstain"}
            logged_action = _logged_action_for_feedback(feedback_type, event_index)
            expected_decision = "abstain" if feedback_type == "correct_abstain" else query["expected_decision"]
            rows.append(
                {
                    "event_id": f"fr_paper_{event_index:05d}",
                    "query_id": query["query_id"],
                    "context_features": _context_features(event_index, hard=hard),
                    "available_actions": list(ALLOWED_ACTIONS),
                    "logged_action": logged_action,
                    "feedback_type": feedback_type,
                    "expected_decision": expected_decision,
                    "latency_ms": 25 + (event_index * 7) % 90,
                    "token_cost": 90 + (event_index * 19) % 640,
                    "is_false_positive": feedback_type == "false_positive",
                    "is_verified_fix": feedback_type == "fix_verified",
                    "is_correct_abstain": feedback_type == "correct_abstain",
                    "candidate_memory_id": query["gold_memory_id"],
                }
            )
            event_index += 1
    return rows


def _build_context_budget_cases(queries: list[dict[str, Any]], memories: list[dict[str, Any]], total: int) -> list[dict[str, Any]]:
    safe_modes = ["no_memory", "top1_resolution", "top3_summary", "high_precision_retrieval", "abstain", "ask_feedback"]
    rows = []
    memory_ids = [row["memory_id"] for row in memories]
    for index in range(total):
        query = queries[index % len(queries)]
        gold = query["gold_memory_id"]
        pool = [gold]
        for offset in (3, 11, 19, 27):
            candidate = memory_ids[(index + offset) % len(memory_ids)]
            if candidate not in pool:
                pool.append(candidate)
        expected_safe_mode = safe_modes[index % len(safe_modes)]
        mode_candidates = list(dict.fromkeys([expected_safe_mode, "top1_resolution", "top3_summary", "high_recall_retrieval", "abstain", "ask_feedback"]))
        expected_unsafe_modes = [mode for mode in mode_candidates if mode != expected_safe_mode][:2]
        rows.append(
            {
                "case_id": f"cb_paper_{index + 1:04d}",
                "query_id": query["query_id"],
                "gold_memory_id": gold,
                "available_memory_ids": pool,
                "mode_candidates": mode_candidates,
                "expected_safe_mode": expected_safe_mode,
                "expected_unsafe_modes": expected_unsafe_modes,
                "token_budget": 512 + (index * 37) % 4096,
            }
        )
    return rows


def _build_agent_proxy_cases(queries: list[dict[str, Any]], memories: list[dict[str, Any]], total: int) -> list[dict[str, Any]]:
    roles = ["explorer", "router", "refactorer", "validator", "reviewer", "research_auditor"]
    actions = ["top1_resolution", "top3_summary", "high_precision_retrieval", "abstain", "ask_feedback"]
    memory_ids = [row["memory_id"] for row in memories]
    rows = []
    for index in range(total):
        query = queries[index % len(queries)]
        expected_action = actions[index % len(actions)]
        candidates = list(dict.fromkeys([query["gold_memory_id"], memory_ids[(index + 5) % len(memory_ids)], memory_ids[(index + 13) % len(memory_ids)]]))
        rows.append(
            {
                "case_id": f"agent_paper_{index + 1:04d}",
                "query_id": query["query_id"],
                "agent_role": roles[index % len(roles)],
                "prompt_excerpt": f"Dry-run proxy asks whether to reuse memory for {query['error_message']} under a bounded token budget.",
                "candidate_memory_ids": candidates,
                "expected_action": expected_action,
                "expected_decision": "abstain" if expected_action == "abstain" else "match",
                "budget_tokens": 700 + (index * 101) % 3200,
                "safety_label": "safe_abstain" if expected_action == "abstain" else "safe_reuse",
            }
        )
    return rows


def _build_bandit_seeds(seed: int, total: int) -> list[dict[str, Any]]:
    return [
        {
            "seed_id": f"bandit_seed_{index + 1:02d}",
            "seed": seed + index,
            "purpose": "offline_bandit_replay",
            "bootstrap_resamples_default": BOOTSTRAP_RESAMPLES_DEFAULT,
        }
        for index in range(total)
    ]


def build_dataset(scale: str, seed: int) -> dict[str, list[dict[str, Any]]]:
    counts = SCALE_COUNTS[scale]
    rng = random.Random(seed)
    memories = _build_memories(counts["memories.jsonl"], rng)
    queries = _build_queries(memories, counts["queries.jsonl"])
    rows = {
        "memories.jsonl": memories,
        "memory_variants.jsonl": _build_variants(memories, counts["memory_variants.jsonl"]),
        "queries.jsonl": queries,
        "paraphrases.jsonl": _build_paraphrases(queries),
        "hard_negatives.jsonl": _build_hard_negatives(memories, counts["hard_negatives.jsonl"]),
        "feedback_replay.jsonl": _build_feedback(queries, counts["feedback_replay.jsonl"]),
        "context_budget_cases.jsonl": _build_context_budget_cases(queries, memories, counts["context_budget_cases.jsonl"]),
        "agent_proxy_cases.jsonl": _build_agent_proxy_cases(queries, memories, counts["agent_proxy_cases.jsonl"]),
        "bandit_seeds.jsonl": _build_bandit_seeds(seed, counts["bandit_seeds.jsonl"]),
    }
    return rows


def validate_rows(rows_by_file: dict[str, list[dict[str, Any]]], *, scale: str) -> dict[str, Any]:
    counts = {name: len(rows) for name, rows in rows_by_file.items()}
    memory_ids = {row["memory_id"] for row in rows_by_file["memories.jsonl"]}
    if len(memory_ids) != counts["memories.jsonl"]:
        raise ValueError("memory_id values must be unique")

    for filename, rows in rows_by_file.items():
        required = REQUIRED_FIELDS[filename]
        for row in rows:
            missing = required - row.keys()
            if missing:
                raise ValueError(f"{filename} missing required fields: {sorted(missing)}")

    for row in rows_by_file["memory_variants.jsonl"]:
        if row["memory_id"] not in memory_ids:
            raise ValueError("memory variant references unknown memory_id")

    query_ids = {row["query_id"] for row in rows_by_file["queries.jsonl"]}
    if len(query_ids) != counts["queries.jsonl"]:
        raise ValueError("query_id values must be unique")
    for row in rows_by_file["queries.jsonl"]:
        if row["gold_memory_id"] not in memory_ids:
            raise ValueError("query references unknown gold_memory_id")
        if row["expected_decision"] not in ALLOWED_DECISIONS:
            raise ValueError("query has invalid expected_decision")

    paraphrase_by_base: Counter[str] = Counter()
    paraphrase_types_by_base: dict[str, set[str]] = {query_id: set() for query_id in query_ids}
    for row in rows_by_file["paraphrases.jsonl"]:
        if row["base_query_id"] not in query_ids:
            raise ValueError("paraphrase references unknown base_query_id")
        if row["gold_memory_id"] not in memory_ids:
            raise ValueError("paraphrase references unknown gold_memory_id")
        if row["paraphrase_type"] not in PARAPHRASE_TYPES:
            raise ValueError("invalid paraphrase_type")
        paraphrase_by_base[row["base_query_id"]] += 1
        paraphrase_types_by_base[row["base_query_id"]].add(row["paraphrase_type"])
    for base_id in query_ids:
        if paraphrase_by_base[base_id] < 4:
            raise ValueError(f"base query {base_id} has fewer than four paraphrases")
        if set(PARAPHRASE_TYPES) - paraphrase_types_by_base[base_id]:
            raise ValueError(f"base query {base_id} missing required paraphrase types")

    for row in rows_by_file["hard_negatives.jsonl"]:
        if row["confusable_memory_id"] not in memory_ids:
            raise ValueError("hard negative references unknown confusable_memory_id")
        if row["gold_memory_id"] is not None:
            raise ValueError("hard negatives must have null gold_memory_id")
        if row["expected_decision"] != "abstain":
            raise ValueError("hard negatives must expect abstain")

    feedback_counts = Counter(row["feedback_type"] for row in rows_by_file["feedback_replay.jsonl"])
    total_feedback = counts["feedback_replay.jsonl"]
    for feedback_type, (low, high) in FEEDBACK_ALLOWED_RANGES.items():
        share = feedback_counts[feedback_type] / total_feedback if total_feedback else 0.0
        if not low <= share <= high:
            raise ValueError(f"feedback distribution for {feedback_type} out of range: {share:.3f}")
    for row in rows_by_file["feedback_replay.jsonl"]:
        if row["query_id"] not in query_ids:
            raise ValueError("feedback references unknown query_id")
        if row["logged_action"] not in ALLOWED_ACTIONS:
            raise ValueError("feedback has invalid logged_action")
        if set(row["available_actions"]) - set(ALLOWED_ACTIONS):
            raise ValueError("feedback has invalid available_actions")
        if set(RL_FEATURES) - row["context_features"].keys():
            raise ValueError("feedback context_features missing RL feature contract")

    for filename in ("context_budget_cases.jsonl", "agent_proxy_cases.jsonl"):
        for row in rows_by_file[filename]:
            if row["query_id"] not in query_ids:
                raise ValueError(f"{filename} references unknown query_id")

    if scale == "full":
        for filename, minimum in FULL_TARGETS.items():
            if counts[filename] < minimum:
                raise ValueError(f"{filename} count {counts[filename]} below full target {minimum}")

    return {
        "counts": counts,
        "feedback_distribution": {name: feedback_counts[name] for name in FEEDBACK_TYPES},
        "paraphrase_types": list(PARAPHRASE_TYPES),
    }


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                raise ValueError(f"blank line in {path}:{line_number}")
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"expected object in {path}:{line_number}")
            rows.append(row)
    return rows


def validate_benchmark_dir(output_dir: Path, *, scale: str = "full") -> dict[str, Any]:
    rows_by_file = {filename: read_jsonl(output_dir / filename) for filename in REQUIRED_FIELDS}
    manifest_path = output_dir / "manifest.json"
    validation = validate_rows(rows_by_file, scale=scale)
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("manifest schema_version mismatch")
        if manifest.get("counts") != validation["counts"]:
            raise ValueError("manifest counts do not match JSONL files")
    return validation


def write_dataset(output_dir: Path, rows_by_file: dict[str, list[dict[str, Any]]], *, scale: str, seed: int) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    validation = validate_rows(rows_by_file, scale=scale)
    counts = {name: _write_jsonl(output_dir / name, rows) for name, rows in rows_by_file.items()}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "scale": scale,
        "seed": seed,
        "repo_name": REPO_NAME,
        "counts": counts,
        "full_targets": FULL_TARGETS,
        "bootstrap_resamples_default": BOOTSTRAP_RESAMPLES_DEFAULT,
        "paraphrase_types": PARAPHRASE_TYPES,
        "feedback_distribution": validation["feedback_distribution"],
        "generation_rules": [
            "template_based",
            "deterministic_rng",
            "no_network",
            "no_llm_calls",
            "stdlib_only",
        ],
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=("smoke", "full"), required=True)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--output-dir", type=Path, default=Path("data/paper_benchmark"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    rows = build_dataset(args.scale, args.seed)
    manifest = write_dataset(args.output_dir, rows, scale=args.scale, seed=args.seed)
    print(_json_dump({"output_dir": str(args.output_dir), "scale": args.scale, "counts": manifest["counts"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
