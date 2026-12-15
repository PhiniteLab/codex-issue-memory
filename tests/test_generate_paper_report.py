from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments import generate_paper_report as report_module  # noqa: E402


REQUIRED_HEADINGS = [
    "## Paper title",
    "## Dataset summary",
    "## Benchmark scale",
    "## Main retrieval performance",
    "## Paraphrase robustness",
    "## Hard-negative safety",
    "## Abstention behavior",
    "## Main algorithm comparison",
    "## RL feedback adaptation",
    "## Reward sensitivity",
    "## Ablation study",
    "## Context-budget trade-off",
    "## Agent dry-run result if available",
    "## Statistical confidence intervals",
    "## Limitations",
    "## Reproducibility commands",
]


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")



def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else [])
        if rows:
            writer.writeheader()
            writer.writerows(rows)



def _populate_required_artifacts(results_dir: Path) -> None:
    _write_json(
        results_dir / "retrieval_results.json",
        {"results": [{"method": "lexical_only", "status": "applicable", "Recall@1": 0.8, "MRR": 0.9, "Top-1 accuracy": 0.8, "mean_latency_ms": 1.2, "query_count": 12}]},
    )
    _write_json(
        results_dir / "paraphrase_results.json",
        {"results": [{"method": "lexical_only", "status": "applicable", "Recall@1 original": 0.8, "Recall@1 paraphrase": 0.75, "MRR original": 0.9, "MRR paraphrase": 0.82, "paraphrase_drop_percent": 6.25, "misleading_paraphrase_false_positive_rate": 0.1, "original_query_count": 12, "paraphrase_query_count": 24}]},
    )
    _write_json(
        results_dir / "hard_negative_results.json",
        {"results": [{"method": "risk_sensitive_thompson", "status": "applicable", "false_positive_rate": 0.1, "correct_abstention_rate": 0.8, "unsafe_injection_rate": 0.05, "ambiguous_safe_rate": 0.2, "case_count": 10}]},
    )
    _write_json(
        results_dir / "abstention_results.json",
        {
            "results": [{"method": "risk_sensitive_thompson", "status": "applicable", "risk": 0.1, "coverage": 0.9, "wrong_abstention_rate": 0.05, "case_count": 20}],
            "risk_coverage_points": [{"method": "risk_sensitive_thompson", "coverage": 0.9, "risk": 0.1}],
        },
    )
    _write_json(
        results_dir / "algorithm_comparison_results.json",
        {
            "methods": ["oracle_upper_bound", "full_rscb_mc"],
            "seeds": [0, 1],
            "episode_count": 5,
            "results": [
                {"method": "oracle_upper_bound", "cumulative_reward": "1.000 [1.000, 1.000]", "false_positive_rate": "0.000 [0.000, 0.000]"},
                {"method": "full_rscb_mc", "cumulative_reward": "0.750 [0.700, 0.800]", "false_positive_rate": "0.100 [0.050, 0.150]"},
            ],
            "ci": [{"metric": "cumulative_reward"}],
            "diagnostics": {"false_positive_acceptance_criterion_met": True},
            "offline_limitation": "offline replay limitation",
        },
    )
    _write_json(
        results_dir / "bandit_replay_results.json",
        {
            "policies": ["oracle_upper_bound", "full_rscb_mc"],
            "seeds": [0, 1],
            "episode_count": 5,
            "rolling_window": 3,
            "results": [
                {"policy_name": "oracle_upper_bound", "cumulative_reward": "1.000 [1.000, 1.000]", "false_positive_adaptation_delta": "0.000 [0.000, 0.000]", "regret_proxy_vs_oracle": "0.000 [0.000, 0.000]"},
                {"policy_name": "full_rscb_mc", "cumulative_reward": "0.700 [0.650, 0.750]", "false_positive_adaptation_delta": "-0.100 [-0.120, -0.080]", "regret_proxy_vs_oracle": "0.300 [0.250, 0.350]"},
            ],
            "offline_limitation": "bandit replay limitation",
        },
    )
    _write_csv(
        results_dir / "bandit_learning_curve.csv",
        [
            {"episode_index": 1, "seed": 0, "policy_name": "full_rscb_mc", "selected_action": "top1", "reward": 0.1, "cumulative_reward": 0.1, "rolling_average_reward": 0.1, "false_positive_seen": False, "cumulative_false_positive_rate": 0.0, "abstain_selected": False, "cumulative_abstention_rate": 0.0, "verified_fix_seen": True, "cumulative_verified_reuse_rate": 1.0, "regret_proxy_vs_oracle": 0.0},
            {"episode_index": 5, "seed": 0, "policy_name": "full_rscb_mc", "selected_action": "top1", "reward": 0.2, "cumulative_reward": 0.3, "rolling_average_reward": 0.15, "false_positive_seen": False, "cumulative_false_positive_rate": 0.0, "abstain_selected": False, "cumulative_abstention_rate": 0.0, "verified_fix_seen": True, "cumulative_verified_reuse_rate": 1.0, "regret_proxy_vs_oracle": 0.0},
        ],
    )
    _write_json(
        results_dir / "reward_sensitivity.json",
        {
            "results": [{"config_id": "cfg_a", "policy_name": "full_rscb_mc", "risk_adjusted_utility": 0.4}],
            "fp_penalty_trend": [{"false_positive_penalty": -4.0, "risk_adjusted_utility": 0.2}],
            "diagnostics": {
                "best_config": {"config_id": "cfg_a", "policy_name": "full_rscb_mc", "risk_adjusted_utility": 0.4},
                "lowest_false_positive_config": {"config_id": "cfg_b", "false_positive_rate": 0.05},
                "metric_ci_over_grid": [{"metric": "risk_adjusted_utility"}],
                "reward_design_limitation": "reward limitation",
            },
            "offline_limitation": "reward limitation offline",
        },
    )
    _write_json(
        results_dir / "ablation_results.json",
        {
            "variants": ["full_rscb_mc", "minus_rules"],
            "results": [
                {"variant": "full_rscb_mc", "status": "applicable", "risk_adjusted_utility": 0.3, "regret_proxy_vs_oracle": 0.1},
                {"variant": "minus_rules", "status": "applicable", "risk_adjusted_utility": 0.1, "regret_proxy_vs_oracle": 0.3},
            ],
            "ci": [{"metric": "risk_adjusted_utility"}],
            "diagnostics": {"not_applicable_variants": ["minus_safe_override"]},
            "offline_limitation": "ablation offline limitation",
        },
    )
    _write_json(
        results_dir / "context_budget_results.json",
        {"results": [{"mode": "top3_summary", "risk_adjusted_utility": 0.5, "estimated_token_cost": 120.0, "estimated_latency_ms": 20.0, "expected_success_proxy": 0.8, "case_count": 12}]},
    )
    _write_json(
        results_dir / "agent_eval_results.json",
        {"results": [{"runner": "policy_memory", "task_success": 0.75, "risk_adjusted_utility": 0.4, "false_memory_injection_count": 0, "task_count": 4}]},
    )



def test_generate_paper_report_writes_required_sections(tmp_path: Path) -> None:
    results_dir = tmp_path / "reports" / "paper"
    _populate_required_artifacts(results_dir)

    output = results_dir / "PAPER_RESULTS_SUMMARY.md"
    summary = report_module.generate_paper_report(results_dir, output)

    assert summary["missing"] == {}
    text = output.read_text(encoding="utf-8")
    for heading in REQUIRED_HEADINGS:
        assert heading in text
    assert "Best Recall@1" in text
    assert "False-positive acceptance criterion: passed" in text
    assert "Optional input not available" not in text



def test_generate_paper_report_reports_missing_and_run_missing_attempts(tmp_path: Path, monkeypatch) -> None:
    results_dir = tmp_path / "reports" / "paper"
    _populate_required_artifacts(results_dir)
    (results_dir / "paraphrase_results.json").unlink()

    def fake_run_experiment(spec: report_module.ArtifactSpec, target_dir: Path) -> report_module.RunAttempt:
        _write_json(
            target_dir / "paraphrase_results.json",
            {"results": [{"method": "patched", "status": "applicable", "Recall@1 original": 0.9, "Recall@1 paraphrase": 0.85, "MRR original": 0.9, "MRR paraphrase": 0.86, "paraphrase_drop_percent": 5.0, "misleading_paraphrase_false_positive_rate": 0.0, "original_query_count": 12, "paraphrase_query_count": 24}]},
        )
        return report_module.RunAttempt(script=spec.experiment_script or "", artifacts=(spec.key,), status="passed", command="fake", details="created paraphrase results")

    monkeypatch.setattr(report_module, "_run_experiment", fake_run_experiment)

    output = results_dir / "summary.md"
    summary = report_module.generate_paper_report(results_dir, output, run_missing=True)

    assert summary["missing"] == {}
    text = output.read_text(encoding="utf-8")
    assert "--run-missing` attempts" in text
    assert "created paraphrase results" in text
    assert "Missing inputs:" not in text


def test_generate_paper_report_cli_accepts_output_dir_alias(tmp_path: Path) -> None:
    results_dir = tmp_path / "reports" / "paper"
    _populate_required_artifacts(results_dir)

    exit_code = report_module.main(["--output-dir", str(results_dir)])

    assert exit_code == 0
    assert (results_dir / "PAPER_RESULTS_SUMMARY.md").exists()
