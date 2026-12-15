from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments import plot_paper_results as plot_module  # noqa: E402


EXPECTED_FIGURES = {
    "feedback_adaptation_curve.png",
    "risk_coverage_curve.png",
    "algorithm_comparison_reward.png",
    "algorithm_comparison_false_positive.png",
    "regret_proxy_vs_oracle.png",
    "ablation_barplot.png",
    "reward_sensitivity_fp_penalty.png",
    "context_budget_tradeoff.png",
}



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



def _populate_plot_inputs(results_dir: Path) -> None:
    _write_json(
        results_dir / "abstention_results.json",
        {"results": [{"method": "full_rscb_mc", "risk": 0.1, "coverage": 0.9}], "risk_coverage_points": [{"method": "full_rscb_mc", "coverage": 0.2, "risk": 0.4}, {"method": "full_rscb_mc", "coverage": 0.9, "risk": 0.1}]},
    )
    _write_json(
        results_dir / "algorithm_comparison_results.json",
        {"results": [{"method": "oracle_upper_bound", "cumulative_reward": "1.0 [1.0, 1.0]", "false_positive_rate": "0.0 [0.0, 0.0]"}, {"method": "full_rscb_mc", "cumulative_reward": "0.8 [0.7, 0.9]", "false_positive_rate": "0.1 [0.05, 0.15]"}]},
    )
    _write_json(
        results_dir / "bandit_replay_results.json",
        {"results": [{"policy_name": "oracle_upper_bound", "regret_proxy_vs_oracle": "0.0 [0.0, 0.0]", "cumulative_reward": "1.0 [1.0, 1.0]", "false_positive_adaptation_delta": "0.0 [0.0, 0.0]"}, {"policy_name": "full_rscb_mc", "regret_proxy_vs_oracle": "0.2 [0.1, 0.3]", "cumulative_reward": "0.8 [0.7, 0.9]", "false_positive_adaptation_delta": "-0.1 [-0.2, 0.0]"}]},
    )
    _write_csv(
        results_dir / "bandit_learning_curve.csv",
        [
            {"episode_index": 1, "seed": 0, "policy_name": "full_rscb_mc", "selected_action": "top1", "reward": 0.1, "cumulative_reward": 0.1, "rolling_average_reward": 0.1, "false_positive_seen": False, "cumulative_false_positive_rate": 0.0, "abstain_selected": False, "cumulative_abstention_rate": 0.0, "verified_fix_seen": True, "cumulative_verified_reuse_rate": 1.0, "regret_proxy_vs_oracle": 0.0},
            {"episode_index": 2, "seed": 0, "policy_name": "full_rscb_mc", "selected_action": "top1", "reward": 0.2, "cumulative_reward": 0.3, "rolling_average_reward": 0.15, "false_positive_seen": False, "cumulative_false_positive_rate": 0.0, "abstain_selected": False, "cumulative_abstention_rate": 0.0, "verified_fix_seen": True, "cumulative_verified_reuse_rate": 1.0, "regret_proxy_vs_oracle": 0.0},
        ],
    )
    _write_json(
        results_dir / "reward_sensitivity.json",
        {"fp_penalty_trend": [{"false_positive_penalty": -4.0, "risk_adjusted_utility": 0.2}, {"false_positive_penalty": -1.0, "risk_adjusted_utility": 0.4}]},
    )
    _write_json(
        results_dir / "ablation_results.json",
        {"results": [{"variant": "full_rscb_mc", "status": "applicable", "cumulative_reward": -1.0, "risk_adjusted_utility": 0.3}, {"variant": "minus_rules", "status": "applicable", "cumulative_reward": -2.0, "risk_adjusted_utility": 0.1}]},
    )
    _write_json(
        results_dir / "context_budget_results.json",
        {"results": [{"mode": "no_memory", "estimated_token_cost": 0.0, "expected_success_proxy": 0.5}, {"mode": "top3_summary", "estimated_token_cost": 100.0, "expected_success_proxy": 0.8}]},
    )


class _FakeAxes:
    def plot(self, *args: Any, **kwargs: Any) -> None:
        return None

    def bar(self, *args: Any, **kwargs: Any) -> None:
        return None

    def scatter(self, *args: Any, **kwargs: Any) -> None:
        return None

    def set_title(self, *args: Any, **kwargs: Any) -> None:
        return None

    def set_xlabel(self, *args: Any, **kwargs: Any) -> None:
        return None

    def set_ylabel(self, *args: Any, **kwargs: Any) -> None:
        return None

    def grid(self, *args: Any, **kwargs: Any) -> None:
        return None

    def legend(self, *args: Any, **kwargs: Any) -> None:
        return None

    def set_xticks(self, *args: Any, **kwargs: Any) -> None:
        return None

    def set_xticklabels(self, *args: Any, **kwargs: Any) -> None:
        return None


class _FakeFigure:
    def tight_layout(self) -> None:
        return None

    def savefig(self, path: str | Path, dpi: int = 150) -> None:
        Path(path).write_bytes(f"fake png dpi={dpi}".encode("utf-8"))


class _FakePyplot:
    def subplots(self, figsize: tuple[float, float] | None = None) -> tuple[_FakeFigure, _FakeAxes]:
        return _FakeFigure(), _FakeAxes()

    def close(self, fig: object) -> None:
        return None



def test_plot_paper_results_handles_missing_matplotlib(tmp_path: Path, monkeypatch) -> None:
    results_dir = tmp_path / "reports" / "paper"
    _populate_plot_inputs(results_dir)

    monkeypatch.setattr(plot_module, "_import_pyplot", lambda: (_ for _ in ()).throw(ModuleNotFoundError("matplotlib")))

    report_path = results_dir / "stage_16_report_plots.md"
    result = plot_module.plot_paper_results(results_dir, report_path=report_path)

    assert report_path.exists()
    assert all(item["status"] == "skipped" for item in result["statuses"])
    text = report_path.read_text(encoding="utf-8")
    assert "matplotlib unavailable" in text
    assert "feedback_adaptation_curve.png" in text



def test_plot_paper_results_generates_expected_pngs_with_fake_matplotlib(tmp_path: Path, monkeypatch) -> None:
    results_dir = tmp_path / "reports" / "paper"
    _populate_plot_inputs(results_dir)
    monkeypatch.setattr(plot_module, "_import_pyplot", lambda: _FakePyplot())

    figures_dir = results_dir / "figures"
    report_path = results_dir / "stage_16_report_plots.md"
    result = plot_module.plot_paper_results(results_dir, figures_dir=figures_dir, report_path=report_path)

    assert {path.name for path in figures_dir.iterdir()} == EXPECTED_FIGURES
    assert all(item["status"] == "generated" for item in result["statuses"])
    text = report_path.read_text(encoding="utf-8")
    assert "Generated figures" in text
    for figure_name in EXPECTED_FIGURES:
        assert figure_name in text


def test_plot_paper_results_cli_accepts_output_dir_alias(tmp_path: Path, monkeypatch) -> None:
    results_dir = tmp_path / "reports" / "paper"
    _populate_plot_inputs(results_dir)
    monkeypatch.setattr(plot_module, "_import_pyplot", lambda: _FakePyplot())

    exit_code = plot_module.main(["--output-dir", str(results_dir)])

    assert exit_code == 0
    assert (results_dir / "stage_16_report_plots.md").exists()
    assert {path.name for path in (results_dir / "figures").iterdir()} == EXPECTED_FIGURES
