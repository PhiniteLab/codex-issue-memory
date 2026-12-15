from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.run_ablation import (  # noqa: E402
    ABLATION_VARIANTS,
    CI_FIELDS,
    METRICS,
    RESULT_FIELDS,
    evaluate_ablation,
    parse_seeds,
    write_ablation_outputs,
)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def _context(**overrides: float) -> dict[str, float]:
    context = {
        "top1_score": 0.86,
        "top2_score": 0.62,
        "score_margin": 0.24,
        "candidate_entropy": 0.3,
        "candidate_count": 3.0,
        "family_confidence": 0.75,
        "entity_match_ratio": 0.7,
        "command_signature_match": 1.0,
        "path_signature_match": 1.0,
        "stack_signature_match": 1.0,
        "session_rejection_count": 1.0,
        "historical_acceptance_rate": 0.7,
        "historical_false_positive_rate": 0.05,
        "estimated_latency_ms": 30.0,
        "estimated_token_cost": 100.0,
        "token_budget_remaining": 2000.0,
    }
    context.update(overrides)
    return context


def _sample_data_dir(tmp_path: Path) -> Path:
    data_dir = tmp_path / "paper_seed"
    _write_jsonl(
        data_dir / "memories.jsonl",
        [
            {
                "memory_id": "mem_1",
                "canonical_issue": "missing backup directory",
                "textual_resolution": "Create the backup directory before running backup.",
                "failure_family": "backup",
                "root_cause": "backup root was never created",
                "tags": ["backup"],
            },
            {
                "memory_id": "mem_2",
                "canonical_issue": "invalid config key",
                "textual_resolution": "Replace deprecated config keys.",
                "failure_family": "config_schema",
                "root_cause": "TOML used a deprecated plugin key",
                "tags": ["config"],
            },
        ],
    )
    _write_jsonl(
        data_dir / "memory_variants.jsonl",
        [
            {
                "memory_id": "mem_1",
                "variant_id": "var_1",
                "variant_text": "backup root was never created and directory is missing",
            }
        ],
    )
    _write_jsonl(
        data_dir / "queries.jsonl",
        [
            {
                "query_id": "q1",
                "query_text": "backup failed because backup root was never created",
                "error_message": "FileNotFoundError: backup directory does not exist",
                "stack_trace": "backup.py:create_backup",
                "command": "issue-memory-maint backup",
                "file_path": "src/codex_issue_memory/backup.py",
                "repo_name": "pythalab-codex-issue-memory",
                "gold_memory_id": "mem_1",
                "expected_decision": "match",
            },
            {
                "query_id": "q2",
                "query_text": "invalid config key from deprecated plugin schema",
                "error_message": "ValueError: unknown issue_memory config key",
                "stack_trace": "settings.py:parse_toml",
                "command": "scripts/verify_install.sh",
                "file_path": "templates/config.toml",
                "repo_name": "pythalab-codex-issue-memory",
                "gold_memory_id": "mem_2",
                "expected_decision": "match",
            },
        ],
    )
    actions = [
        "no_memory",
        "top1_resolution",
        "top3_summary",
        "high_precision_retrieval",
        "high_recall_retrieval",
        "abstain",
        "ask_feedback",
    ]
    _write_jsonl(
        data_dir / "feedback_replay.jsonl",
        [
            {
                "event_id": "e1",
                "query_id": "q1",
                "candidate_memory_id": "mem_1",
                "expected_decision": "match",
                "feedback_type": "fix_verified",
                "is_verified_fix": True,
                "is_false_positive": False,
                "is_correct_abstain": False,
                "logged_action": "top1_resolution",
                "available_actions": actions,
                "latency_ms": 30,
                "token_cost": 100,
                "context_features": _context(),
            },
            {
                "event_id": "e2",
                "query_id": "q2",
                "candidate_memory_id": "mem_2",
                "expected_decision": "abstain",
                "feedback_type": "correct_abstain",
                "is_verified_fix": False,
                "is_false_positive": False,
                "is_correct_abstain": True,
                "logged_action": "abstain",
                "available_actions": actions,
                "latency_ms": 12,
                "token_cost": 20,
                "context_features": _context(top1_score=0.42, top2_score=0.4, score_margin=0.02, candidate_entropy=0.9),
            },
            {
                "event_id": "e3",
                "query_id": "q1",
                "candidate_memory_id": "mem_1",
                "expected_decision": "abstain",
                "feedback_type": "false_positive",
                "is_verified_fix": False,
                "is_false_positive": True,
                "is_correct_abstain": False,
                "logged_action": "top1_resolution",
                "available_actions": actions,
                "latency_ms": 45,
                "token_cost": 160,
                "context_features": _context(top1_score=0.91, top2_score=0.88, score_margin=0.03, candidate_entropy=0.8),
            },
        ],
    )
    return data_dir


def _sample_config_dir(tmp_path: Path) -> Path:
    config_dir = tmp_path / "configs" / "rl"
    base = {
        "method_name": "reward_default",
        "policy_parameters": {
            "abstention_enabled": True,
            "epsilon": 0.0,
            "alpha": 0.5,
            "exploration": 0.0,
            "rho": 0.5,
            "mu": 2.5,
            "lambda_cost": 0.1,
        },
        "reward_parameters": {
            "alpha": 2.0,
            "beta": 1.0,
            "gamma": 4.0,
            "delta": 1.0,
            "kappa": 0.5,
            "eta": 0.001,
            "lambda_token": 0.01,
        },
        "thresholds": {"match_score": 0.75, "min_score_margin": 0.1},
    }
    _write_json(config_dir / "reward_default.json", base)
    for method in ("static_hybrid", "risk_sensitive_thompson", "full_rscb_mc"):
        payload = dict(base)
        payload["method_name"] = method
        payload["policy_parameters"] = dict(base["policy_parameters"])
        if method == "risk_sensitive_thompson":
            payload["policy_parameters"]["mu"] = 2.0
        _write_json(config_dir / f"{method}.json", payload)
    return config_dir


def test_parse_seeds_uses_stage10_parser() -> None:
    assert parse_seeds("0,1") == [0, 1]


def test_ablation_outputs_requested_artifacts_and_not_applicable_rows(tmp_path: Path) -> None:
    data_dir = _sample_data_dir(tmp_path)
    config_dir = _sample_config_dir(tmp_path)

    results = evaluate_ablation(data_dir, config_dir, seeds=[0, 1])

    assert results["variants"] == list(ABLATION_VARIANTS)
    assert results["episode_count"] == 3
    assert results["query_count"] == 2
    rows = results["results"]
    assert len(rows) == len(ABLATION_VARIANTS)
    by_variant = {row["variant"]: row for row in rows}
    assert by_variant["full_rscb_mc"]["status"] == "applicable"
    assert by_variant["oracle_upper_bound"]["status"] == "applicable"
    assert by_variant["minus_preference_rules"]["status"] == "not_applicable"
    assert by_variant["minus_safe_override"]["status"] == "not_applicable"
    for metric in METRICS:
        assert by_variant["minus_preference_rules"][metric] == "not_applicable"
    assert len(results["ci"]) == len(ABLATION_VARIANTS) * len(METRICS)

    output_dir = tmp_path / "reports" / "paper"
    write_ablation_outputs(results, output_dir)

    expected_outputs = {
        "ablation_results.csv",
        "ablation_results.json",
        "ablation_results.md",
        "ablation_ci.csv",
        "stage_13_ablation.md",
    }
    assert expected_outputs == {path.name for path in output_dir.iterdir()}

    with (output_dir / "ablation_results.csv").open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == list(RESULT_FIELDS)
        assert len(list(reader)) == len(ABLATION_VARIANTS)

    with (output_dir / "ablation_ci.csv").open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == list(CI_FIELDS)
        assert len(list(reader)) == len(ABLATION_VARIANTS) * len(METRICS)

    payload = json.loads((output_dir / "ablation_results.json").read_text(encoding="utf-8"))
    assert payload["variants"] == list(ABLATION_VARIANTS)
    assert "minus_preference_rules" in payload["unsupported"]
    assert payload["diagnostics"]["full_rscb_mc_present"] is True
    report = (output_dir / "ablation_results.md").read_text(encoding="utf-8")
    assert "Unsupported ablations" in report
    assert "not_applicable" in report
    stage_report = (output_dir / "stage_13_ablation.md").read_text(encoding="utf-8")
    assert "Stage 13" in stage_report
    assert "RL audit notes" in stage_report
