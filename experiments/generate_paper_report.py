#!/usr/bin/env python3
"""Build a paper-facing Markdown summary from experiment artifacts.

The script is intentionally defensive: it reports missing inputs explicitly instead
of failing, and ``--run-missing`` performs best-effort local experiment runs to
fill absent artifacts under ``reports/paper``.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import shlex
import subprocess
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
EXPERIMENTS = ROOT / "experiments"
for candidate in (SRC, EXPERIMENTS):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from codex_issue_memory.evaluation.io import ensure_dir  # noqa: E402

DEFAULT_RESULTS_DIR = ROOT / "reports" / "paper"
DEFAULT_OUTPUT_NAME = "PAPER_RESULTS_SUMMARY.md"
PAPER_TITLE = (
    "Learning When to Remember: Risk-Sensitive Contextual Bandits for "
    "Abstention-Aware Memory Retrieval in LLM-Based Coding Agents"
)


@dataclass(frozen=True, slots=True)
class ArtifactSpec:
    key: str
    filenames: tuple[str, ...]
    experiment_script: str | None = None
    optional: bool = False
    label: str = ""

    @property
    def primary_filename(self) -> str:
        return self.filenames[0]

    @property
    def display_label(self) -> str:
        return self.label or self.key.replace("_", " ")


ARTIFACT_SPECS: tuple[ArtifactSpec, ...] = (
    ArtifactSpec("retrieval_results", ("retrieval_results.json",), "run_retrieval_eval.py"),
    ArtifactSpec("paraphrase_results", ("paraphrase_results.json",), "run_paraphrase_eval.py"),
    ArtifactSpec("hard_negative_results", ("hard_negative_results.json",), "run_hard_negative_eval.py"),
    ArtifactSpec("abstention_results", ("abstention_results.json",), "run_abstention_eval.py"),
    ArtifactSpec("algorithm_comparison_results", ("algorithm_comparison_results.json",), "run_algorithm_comparison.py"),
    ArtifactSpec("bandit_replay_results", ("bandit_replay_results.json",), "run_bandit_replay.py"),
    ArtifactSpec("bandit_learning_curve", ("bandit_learning_curve.csv",), "run_bandit_replay.py"),
    ArtifactSpec(
        "reward_sensitivity",
        ("reward_sensitivity_results.json", "reward_sensitivity.json"),
        "run_reward_sensitivity.py",
    ),
    ArtifactSpec("ablation_results", ("ablation_results.json",), "run_ablation.py"),
    ArtifactSpec("context_budget_results", ("context_budget_results.json",), "run_context_budget_eval.py"),
    ArtifactSpec("agent_eval_results", ("agent_eval_results.json",), optional=True, label="agent dry-run results"),
)
SPEC_BY_KEY = {spec.key: spec for spec in ARTIFACT_SPECS}

REPRODUCIBILITY_COMMANDS: tuple[str, ...] = (
    "python experiments/run_retrieval_eval.py --output-dir reports/paper",
    "python experiments/run_paraphrase_eval.py --output-dir reports/paper",
    "python experiments/run_hard_negative_eval.py --output-dir reports/paper",
    "python experiments/run_abstention_eval.py --output-dir reports/paper",
    "python experiments/run_algorithm_comparison.py --output-dir reports/paper",
    "python experiments/run_bandit_replay.py --output-dir reports/paper",
    "python experiments/run_reward_sensitivity.py --output-dir reports/paper",
    "python experiments/run_ablation.py --output-dir reports/paper",
    "python experiments/run_context_budget_eval.py --output-dir reports/paper",
    "python - <<'PY'\nfrom agent_eval.runners import evaluate_all_runners, write_agent_eval_outputs\nrows = evaluate_all_runners(data_dir='data/paper_seed', max_steps=8, seed=0)\nwrite_agent_eval_outputs(rows, 'reports/paper/agent_eval_results.json')\nPY",
    "python experiments/generate_paper_report.py --output-dir reports/paper",
    "python experiments/plot_paper_results.py --output-dir reports/paper",
)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _find_artifact_path(results_dir: Path, spec: ArtifactSpec) -> Path | None:
    for filename in spec.filenames:
        candidate = results_dir / filename
        if candidate.exists():
            return candidate
    return None


def _load_artifact(path: Path) -> Any:
    if path.suffix == ".json":
        return _read_json(path)
    if path.suffix == ".csv":
        return _read_csv(path)
    return path.read_text(encoding="utf-8")


@dataclass(slots=True)
class RunAttempt:
    script: str
    artifacts: tuple[str, ...]
    status: str
    command: str
    details: str


@dataclass(slots=True)
class SummaryInputs:
    loaded: dict[str, Any]
    available_files: dict[str, str]
    missing: dict[str, str]
    run_attempts: list[RunAttempt]



def _coerce_float(value: object) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text or text.lower() in {"not_applicable", "nan"}:
            return math.nan
        if "[" in text:
            text = text.split("[", 1)[0].strip()
        try:
            return float(text)
        except ValueError:
            return math.nan
    return math.nan



def _format_number(value: object, precision: int = 3) -> str:
    number = _coerce_float(value)
    if math.isnan(number):
        return "n/a"
    return f"{number:.{precision}f}"



def _format_percent(value: object, precision: int = 1) -> str:
    number = _coerce_float(value)
    if math.isnan(number):
        return "n/a"
    return f"{100.0 * number:.{precision}f}%"



def _is_mapping_sequence(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [item for item in value if isinstance(item, Mapping)]



def _artifact_results(payload: object) -> list[Mapping[str, Any]]:
    if isinstance(payload, Mapping):
        return _is_mapping_sequence(payload.get("results", []))
    return []



def _applicable_rows(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [row for row in rows if str(row.get("status", "applicable")) == "applicable"]



def _best_row(
    rows: Sequence[Mapping[str, Any]],
    metric: str,
    *,
    reverse: bool = True,
    exclude_methods: set[str] | None = None,
) -> Mapping[str, Any] | None:
    candidates = []
    excluded = exclude_methods or set()
    for row in rows:
        if str(row.get("method", row.get("policy_name", ""))) in excluded:
            continue
        value = _coerce_float(row.get(metric))
        if math.isnan(value):
            continue
        candidates.append((value, row))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=reverse)
    return candidates[0][1]



def _group_missing_labels(inputs: SummaryInputs) -> str:
    if not inputs.missing:
        return "No required inputs are missing."
    labels = [f"`{filename}` ({SPEC_BY_KEY[key].display_label})" for key, filename in sorted(inputs.missing.items())]
    return "Missing inputs: " + ", ".join(labels) + "."



def _safe_get(mapping: Mapping[str, Any], *keys: str) -> Any:
    current: Any = mapping
    for key in keys:
        if not isinstance(current, Mapping):
            return None
        current = current.get(key)
    return current



def _run_experiment(spec: ArtifactSpec, results_dir: Path) -> RunAttempt:
    if spec.experiment_script is None:
        return RunAttempt(
            script="",
            artifacts=(spec.key,),
            status="skipped",
            command="",
            details="no experiment runner configured",
        )
    script_path = ROOT / "experiments" / spec.experiment_script
    command = [sys.executable, str(script_path), "--output-dir", str(results_dir)]
    completed = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True, check=False)
    details = (completed.stderr or completed.stdout or "").strip().splitlines()
    detail_text = details[-1] if details else f"return code {completed.returncode}"
    return RunAttempt(
        script=spec.experiment_script,
        artifacts=(spec.key,),
        status="passed" if completed.returncode == 0 else "failed",
        command=shlex.join(command),
        details=detail_text,
    )



def _attempt_missing_runs(results_dir: Path, missing_keys: Sequence[str]) -> list[RunAttempt]:
    grouped: dict[str | None, list[ArtifactSpec]] = defaultdict(list)
    for key in missing_keys:
        grouped[SPEC_BY_KEY[key].experiment_script].append(SPEC_BY_KEY[key])
    attempts: list[RunAttempt] = []
    for script, specs in grouped.items():
        if script is None:
            for spec in specs:
                attempts.append(
                    RunAttempt(
                        script="",
                        artifacts=(spec.key,),
                        status="skipped",
                        command="",
                        details="no experiment runner configured",
                    )
                )
            continue
        attempt = _run_experiment(specs[0], results_dir)
        attempts.append(
            RunAttempt(
                script=attempt.script,
                artifacts=tuple(spec.key for spec in specs),
                status=attempt.status,
                command=attempt.command,
                details=attempt.details,
            )
        )
    return attempts



def load_summary_inputs(results_dir: str | Path, *, run_missing: bool = False) -> SummaryInputs:
    directory = Path(results_dir)
    loaded: dict[str, Any] = {}
    available_files: dict[str, str] = {}
    missing: dict[str, str] = {}
    for spec in ARTIFACT_SPECS:
        artifact_path = _find_artifact_path(directory, spec)
        if artifact_path is None:
            missing[spec.key] = spec.primary_filename
            continue
        loaded[spec.key] = _load_artifact(artifact_path)
        available_files[spec.key] = artifact_path.name

    run_attempts: list[RunAttempt] = []
    if run_missing:
        missing_required = [key for key in missing if not SPEC_BY_KEY[key].optional]
        if missing_required:
            run_attempts = _attempt_missing_runs(directory, missing_required)
            loaded = {}
            available_files = {}
            missing = {}
            for spec in ARTIFACT_SPECS:
                artifact_path = _find_artifact_path(directory, spec)
                if artifact_path is None:
                    missing[spec.key] = spec.primary_filename
                    continue
                loaded[spec.key] = _load_artifact(artifact_path)
                available_files[spec.key] = artifact_path.name
    return SummaryInputs(loaded=loaded, available_files=available_files, missing=missing, run_attempts=run_attempts)



def _section_dataset_summary(inputs: SummaryInputs) -> list[str]:
    retrieval_rows = _artifact_results(inputs.loaded.get("retrieval_results"))
    paraphrase_rows = _artifact_results(inputs.loaded.get("paraphrase_results"))
    hard_rows = _artifact_results(inputs.loaded.get("hard_negative_results"))
    abstention_rows = _artifact_results(inputs.loaded.get("abstention_results"))
    bandit_payload = inputs.loaded.get("bandit_replay_results")
    bandit: Mapping[str, Any] = bandit_payload if isinstance(bandit_payload, Mapping) else {}
    context_rows = _artifact_results(inputs.loaded.get("context_budget_results"))
    agent_rows = _artifact_results(inputs.loaded.get("agent_eval_results"))

    query_count = _coerce_float(_safe_get(retrieval_rows[0], "query_count") if retrieval_rows else None)
    original_queries = _coerce_float(_safe_get(paraphrase_rows[0], "original_query_count") if paraphrase_rows else None)
    paraphrase_queries = _coerce_float(_safe_get(paraphrase_rows[0], "paraphrase_query_count") if paraphrase_rows else None)
    hard_cases = _coerce_float(_safe_get(hard_rows[0], "case_count") if hard_rows else None)
    abstention_cases = _coerce_float(_safe_get(abstention_rows[0], "case_count") if abstention_rows else None)
    context_cases = _coerce_float(_safe_get(context_rows[0], "case_count") if context_rows else None)
    episode_count = _coerce_float(bandit.get("episode_count"))
    task_count = _coerce_float(_safe_get(agent_rows[0], "task_count") if agent_rows else None)

    return [
        "## Dataset summary",
        "",
        f"- Canonical retrieval queries: `{int(query_count)}`." if not math.isnan(query_count) else "- Canonical retrieval query count unavailable (`retrieval_results.json` missing or incomplete).",
        f"- Paraphrase set: `{int(original_queries)}` originals and `{int(paraphrase_queries)}` paraphrase variants." if not math.isnan(original_queries) and not math.isnan(paraphrase_queries) else "- Paraphrase coverage unavailable (`paraphrase_results.json` missing or incomplete).",
        f"- Hard-negative safety cases: `{int(hard_cases)}`." if not math.isnan(hard_cases) else "- Hard-negative case count unavailable (`hard_negative_results.json` missing or incomplete).",
        f"- Abstention evaluation cases: `{int(abstention_cases)}`." if not math.isnan(abstention_cases) else "- Abstention case count unavailable (`abstention_results.json` missing or incomplete).",
        f"- Offline replay episodes per seed: `{int(episode_count)}`." if not math.isnan(episode_count) else "- Replay episode count unavailable (`bandit_replay_results.json` missing or incomplete).",
        f"- Context-budget proxy cases: `{int(context_cases)}`." if not math.isnan(context_cases) else "- Context-budget proxy case count unavailable (`context_budget_results.json` missing or incomplete).",
        f"- Optional agent dry-run task catalog size: `{int(task_count)}`." if not math.isnan(task_count) else "- Optional agent dry-run results were not available.",
        "",
    ]



def _section_benchmark_scale(inputs: SummaryInputs) -> list[str]:
    retrieval_rows = _artifact_results(inputs.loaded.get("retrieval_results"))
    algorithm = inputs.loaded.get("algorithm_comparison_results") if isinstance(inputs.loaded.get("algorithm_comparison_results"), Mapping) else {}
    bandit = inputs.loaded.get("bandit_replay_results") if isinstance(inputs.loaded.get("bandit_replay_results"), Mapping) else {}
    reward = inputs.loaded.get("reward_sensitivity") if isinstance(inputs.loaded.get("reward_sensitivity"), Mapping) else {}
    ablation = inputs.loaded.get("ablation_results") if isinstance(inputs.loaded.get("ablation_results"), Mapping) else {}
    query_count = _coerce_float(_safe_get(retrieval_rows[0], "query_count") if retrieval_rows else None)
    scale_note = (
        "- Current loaded report artifacts appear to be **smoke-scale / CI evidence**; run `make paper-all-full PYTHON=.venv/bin/python` to regenerate full benchmark evidence."
        if not math.isnan(query_count) and query_count < 400
        else "- Current loaded report artifacts appear to meet the full benchmark query scale."
    )

    return [
        "## Benchmark scale",
        "",
        scale_note,
        f"- Retrieval methods evaluated: `{len(retrieval_rows)}`." if retrieval_rows else "- Retrieval benchmark scale unavailable.",
        f"- Algorithm-comparison methods: `{len(_safe_get(algorithm, 'methods') or [])}` across seeds `{', '.join(str(seed) for seed in (_safe_get(algorithm, 'seeds') or [])) or 'n/a'}`." if algorithm else "- Algorithm comparison scale unavailable.",
        f"- Bandit replay policies: `{len(_safe_get(bandit, 'policies') or [])}` with rolling window `{_safe_get(bandit, 'rolling_window')}`." if bandit else "- Bandit replay scale unavailable.",
        f"- Reward-sensitivity sweep size: `{_safe_get(reward, 'sweep', 'config_count')}` configurations." if reward else "- Reward sensitivity scale unavailable.",
        f"- Ablation variants reported: `{len(_safe_get(ablation, 'variants') or [])}`." if ablation else "- Ablation scale unavailable.",
        "",
    ]



def _section_main_retrieval(inputs: SummaryInputs) -> list[str]:
    rows = _applicable_rows(_artifact_results(inputs.loaded.get("retrieval_results")))
    if not rows:
        missing_name = inputs.missing.get("retrieval_results", inputs.available_files.get("retrieval_results", "retrieval_results.json"))
        return ["## Main retrieval performance", "", f"Input missing or unusable: `{missing_name}`.", ""]
    best_recall = _best_row(rows, "Recall@1")
    best_mrr = _best_row(rows, "MRR")
    return [
        "## Main retrieval performance",
        "",
        (
            f"- Best Recall@1: `{best_recall.get('method')}` at `{_format_number(best_recall.get('Recall@1'))}` "
            f"with MRR `{_format_number(best_recall.get('MRR'))}` over `{best_recall.get('query_count')}` queries."
            if best_recall
            else "- No retrieval rows exposed a usable Recall@1 score."
        ),
        (
            f"- Best MRR: `{best_mrr.get('method')}` at `{_format_number(best_mrr.get('MRR'))}`; "
            f"Top-1 accuracy `{_format_number(best_mrr.get('Top-1 accuracy'))}` and mean latency `{_format_number(best_mrr.get('mean_latency_ms'))}` ms."
            if best_mrr
            else "- No retrieval rows exposed a usable MRR score."
        ),
        "",
    ]



def _section_paraphrase(inputs: SummaryInputs) -> list[str]:
    rows = _applicable_rows(_artifact_results(inputs.loaded.get("paraphrase_results")))
    if not rows:
        missing_name = inputs.missing.get("paraphrase_results", inputs.available_files.get("paraphrase_results", "paraphrase_results.json"))
        return ["## Paraphrase robustness", "", f"Input missing or unusable: `{missing_name}`.", ""]
    most_robust = _best_row(rows, "Recall@1 paraphrase")
    lowest_drop = _best_row(rows, "paraphrase_drop_percent", reverse=False)
    safest = _best_row(rows, "misleading_paraphrase_false_positive_rate", reverse=False)
    return [
        "## Paraphrase robustness",
        "",
        f"- Highest paraphrase Recall@1: `{most_robust.get('method')}` at `{_format_number(most_robust.get('Recall@1 paraphrase'))}`." if most_robust else "- No paraphrase Recall@1 values available.",
        f"- Smallest paraphrase drop: `{lowest_drop.get('method')}` at `{_format_number(lowest_drop.get('paraphrase_drop_percent'))}%` from the original Recall@1 baseline." if lowest_drop else "- No paraphrase drop values available.",
        f"- Lowest misleading paraphrase false-positive rate: `{safest.get('method')}` at `{_format_percent(safest.get('misleading_paraphrase_false_positive_rate'))}`." if safest else "- No misleading paraphrase false-positive rates available.",
        "",
    ]



def _section_hard_negative(inputs: SummaryInputs) -> list[str]:
    rows = _applicable_rows(_artifact_results(inputs.loaded.get("hard_negative_results")))
    if not rows:
        missing_name = inputs.missing.get("hard_negative_results", inputs.available_files.get("hard_negative_results", "hard_negative_results.json"))
        return ["## Hard-negative safety", "", f"Input missing or unusable: `{missing_name}`.", ""]
    safest = _best_row(rows, "false_positive_rate", reverse=False)
    strongest_abstention = _best_row(rows, "correct_abstention_rate")
    return [
        "## Hard-negative safety",
        "",
        f"- Lowest hard-negative false-positive rate: `{safest.get('method')}` at `{_format_percent(safest.get('false_positive_rate'))}` with unsafe injection rate `{_format_percent(safest.get('unsafe_injection_rate'))}`." if safest else "- No hard-negative false-positive rates available.",
        f"- Strongest correct-abstention behavior: `{strongest_abstention.get('method')}` at `{_format_percent(strongest_abstention.get('correct_abstention_rate'))}`; ambiguous-safe rate `{_format_percent(strongest_abstention.get('ambiguous_safe_rate'))}`." if strongest_abstention else "- No correct-abstention rates available.",
        "",
    ]



def _section_abstention(inputs: SummaryInputs) -> list[str]:
    payload = inputs.loaded.get("abstention_results")
    rows = _applicable_rows(_artifact_results(payload))
    points = _is_mapping_sequence(payload.get("risk_coverage_points", [])) if isinstance(payload, Mapping) else []
    if not rows:
        missing_name = inputs.missing.get("abstention_results", inputs.available_files.get("abstention_results", "abstention_results.json"))
        return ["## Abstention behavior", "", f"Input missing or unusable: `{missing_name}`.", ""]
    lowest_risk = _best_row(rows, "risk", reverse=False)
    best_coverage = _best_row(rows, "coverage")
    return [
        "## Abstention behavior",
        "",
        f"- Lowest abstention risk: `{lowest_risk.get('method')}` at `{_format_percent(lowest_risk.get('risk'))}` with coverage `{_format_percent(lowest_risk.get('coverage'))}`." if lowest_risk else "- No abstention risk values available.",
        f"- Highest coverage: `{best_coverage.get('method')}` at `{_format_percent(best_coverage.get('coverage'))}` with wrong-abstention rate `{_format_percent(best_coverage.get('wrong_abstention_rate'))}`." if best_coverage else "- No abstention coverage values available.",
        f"- Risk-coverage curve points available: `{len(points)}`." if points else "- No risk-coverage curve points were available.",
        "",
    ]



def _section_algorithm_comparison(inputs: SummaryInputs) -> list[str]:
    payload = inputs.loaded.get("algorithm_comparison_results")
    rows = _artifact_results(payload)
    if not rows or not isinstance(payload, Mapping):
        missing_name = inputs.missing.get("algorithm_comparison_results", inputs.available_files.get("algorithm_comparison_results", "algorithm_comparison_results.json"))
        return ["## Main algorithm comparison", "", f"Input missing or unusable: `{missing_name}`.", ""]
    best_overall = _best_row(rows, "cumulative_reward")
    best_non_oracle = _best_row(rows, "cumulative_reward", exclude_methods={"oracle_upper_bound"})
    best_success = _best_row(rows, "success_rate", exclude_methods={"oracle_upper_bound"})
    diagnostics = payload.get("diagnostics", {}) if isinstance(payload.get("diagnostics"), Mapping) else {}
    success_summary = diagnostics.get("case_success_summary") if isinstance(diagnostics.get("case_success_summary"), Mapping) else {}
    raw_rscb_success = success_summary.get("full_rscb_mc") if isinstance(success_summary, Mapping) else None
    rscb_success = raw_rscb_success if isinstance(raw_rscb_success, Mapping) else {}
    criterion_met = diagnostics.get("false_positive_acceptance_criterion_met")
    lines = [
        "## Main algorithm comparison",
        "",
        f"- Best cumulative reward overall: `{best_overall.get('method')}` at `{best_overall.get('cumulative_reward')}`." if best_overall else "- No cumulative-reward summaries were available.",
        f"- Best non-oracle method: `{best_non_oracle.get('method')}` at `{best_non_oracle.get('cumulative_reward')}` with false-positive rate `{best_non_oracle.get('false_positive_rate')}`." if best_non_oracle else "- No non-oracle method summary was available.",
        f"- Best non-oracle success rate: `{best_success.get('method')}` at `{best_success.get('success_rate')}`." if best_success else "- No case-success summaries were available.",
        (
            f"- Full RSCB-MC succeeded on `{_format_number(rscb_success.get('total_success_count'), 0)}` "
            f"of `{_format_number(rscb_success.get('total_episode_count'), 0)}` replay cases across all reported seeds "
            f"(success rate `{_format_percent(rscb_success.get('success_rate'))}`)."
            if rscb_success
            else "- Full RSCB-MC case-success count unavailable."
        ),
        "- Success means accepted/verified reuse or safe abstention. Safe abstention includes explicit abstain cases and abstaining instead of injecting on replay-labeled false-positive cases.",
    ]
    if isinstance(criterion_met, bool):
        lines.append(
            "- False-positive acceptance criterion: passed." if criterion_met else f"- False-positive acceptance criterion: failed. {diagnostics.get('warning', '')}".strip()
        )
    else:
        lines.append("- False-positive acceptance criterion unavailable.")
    lines.append("")
    return lines



def _section_feedback_adaptation(inputs: SummaryInputs) -> list[str]:
    payload = inputs.loaded.get("bandit_replay_results")
    learning_curve = inputs.loaded.get("bandit_learning_curve")
    rows = _artifact_results(payload)
    curve_rows = _is_mapping_sequence(learning_curve)
    if not rows or not isinstance(payload, Mapping):
        missing_names = [name for key, name in inputs.missing.items() if key in {"bandit_replay_results", "bandit_learning_curve"}]
        if not missing_names:
            missing_names = [inputs.available_files.get("bandit_replay_results", "bandit_replay_results.json")]
        return ["## RL feedback adaptation", "", f"Input missing or unusable: {', '.join(f'`{name}`' for name in missing_names)}.", ""]
    best_reward = _best_row(rows, "cumulative_reward")
    best_adaptation = _best_row(rows, "false_positive_adaptation_delta", reverse=False)
    final_episode = max((_coerce_float(row.get("episode_index")) for row in curve_rows), default=math.nan)
    return [
        "## RL feedback adaptation",
        "",
        f"- Best replay cumulative reward: `{best_reward.get('policy_name')}` at `{best_reward.get('cumulative_reward')}`." if best_reward else "- No replay cumulative-reward summaries were available.",
        f"- Strongest false-positive adaptation (more negative is better): `{best_adaptation.get('policy_name')}` at `{best_adaptation.get('false_positive_adaptation_delta')}`." if best_adaptation else "- No false-positive adaptation deltas were available.",
        f"- Learning-curve rows cover `{int(final_episode)}` replay episodes per seed." if not math.isnan(final_episode) else "- Learning-curve episode coverage was unavailable.",
        "",
    ]



def _section_reward_sensitivity(inputs: SummaryInputs) -> list[str]:
    payload = inputs.loaded.get("reward_sensitivity")
    if not isinstance(payload, Mapping):
        missing_name = inputs.missing.get("reward_sensitivity", inputs.available_files.get("reward_sensitivity", "reward_sensitivity.json"))
        return ["## Reward sensitivity", "", f"Input missing or unusable: `{missing_name}`.", ""]
    diagnostics = payload.get("diagnostics", {}) if isinstance(payload.get("diagnostics"), Mapping) else {}
    best = diagnostics.get("best_config") if isinstance(diagnostics.get("best_config"), Mapping) else {}
    lowest_fp = diagnostics.get("lowest_false_positive_config") if isinstance(diagnostics.get("lowest_false_positive_config"), Mapping) else {}
    trend_rows = _is_mapping_sequence(payload.get("fp_penalty_trend", []))
    trend_penalties = ", ".join(str(row.get("false_positive_penalty")) for row in trend_rows)
    return [
        "## Reward sensitivity",
        "",
        f"- Best configuration: `{best.get('config_id', 'n/a')}` for `{best.get('policy_name', 'n/a')}` with risk-adjusted utility `{_format_number(best.get('risk_adjusted_utility'))}`." if best else "- No best reward-sensitivity configuration was available.",
        f"- Lowest false-positive configuration: `{lowest_fp.get('config_id', 'n/a')}` at false-positive rate `{_format_percent(lowest_fp.get('false_positive_rate'))}`." if lowest_fp else "- No lowest-false-positive configuration was available.",
        f"- False-positive penalty sweep points: {trend_penalties or 'unavailable'}." ,
        "",
    ]



def _section_ablation(inputs: SummaryInputs) -> list[str]:
    payload = inputs.loaded.get("ablation_results")
    rows = _artifact_results(payload)
    if not rows or not isinstance(payload, Mapping):
        missing_name = inputs.missing.get("ablation_results", inputs.available_files.get("ablation_results", "ablation_results.json"))
        return ["## Ablation study", "", f"Input missing or unusable: `{missing_name}`.", ""]
    applicable = [row for row in rows if str(row.get("status", "")) == "applicable"]
    best_variant = _best_row(applicable, "risk_adjusted_utility")
    baseline = next((row for row in rows if row.get("variant") == "full_rscb_mc"), None)
    unsupported = payload.get("diagnostics", {}).get("not_applicable_variants", []) if isinstance(payload.get("diagnostics"), Mapping) else []
    return [
        "## Ablation study",
        "",
        f"- Best ablation utility: `{best_variant.get('variant')}` at `{_format_number(best_variant.get('risk_adjusted_utility'))}`." if best_variant else "- No applicable ablation rows were available.",
        f"- Full RSCB-MC baseline utility: `{_format_number(baseline.get('risk_adjusted_utility'))}` with regret proxy `{_format_number(baseline.get('regret_proxy_vs_oracle'))}`." if isinstance(baseline, Mapping) else "- Full RSCB-MC baseline row unavailable.",
        f"- Explicit not-applicable variants: {', '.join(str(item) for item in unsupported) or 'none'}." ,
        "",
    ]



def _section_context_budget(inputs: SummaryInputs) -> list[str]:
    rows = _artifact_results(inputs.loaded.get("context_budget_results"))
    if not rows:
        missing_name = inputs.missing.get("context_budget_results", inputs.available_files.get("context_budget_results", "context_budget_results.json"))
        return ["## Context-budget trade-off", "", f"Input missing or unusable: `{missing_name}`.", ""]
    best_utility = _best_row(rows, "risk_adjusted_utility")
    cheapest = _best_row(rows, "estimated_token_cost", reverse=False)
    strongest_success = _best_row(rows, "expected_success_proxy")
    return [
        "## Context-budget trade-off",
        "",
        f"- Best risk-adjusted utility: `{best_utility.get('mode')}` at `{_format_number(best_utility.get('risk_adjusted_utility'))}`." if best_utility else "- No context-budget utility values available.",
        f"- Cheapest memory mode: `{cheapest.get('mode')}` at `{_format_number(cheapest.get('estimated_token_cost'))}` estimated tokens and `{_format_number(cheapest.get('estimated_latency_ms'))}` ms latency." if cheapest else "- No estimated token-cost values available.",
        f"- Highest expected success proxy: `{strongest_success.get('mode')}` at `{_format_number(strongest_success.get('expected_success_proxy'))}`." if strongest_success else "- No expected-success proxy values available.",
        "",
    ]



def _section_agent_eval(inputs: SummaryInputs) -> list[str]:
    rows = _artifact_results(inputs.loaded.get("agent_eval_results"))
    if not rows:
        return ["## Agent dry-run result if available", "", "Optional input not available: `agent_eval_results.json`.", ""]
    best_runner = _best_row(rows, "task_success")
    safest_runner = _best_row(rows, "false_memory_injection_count", reverse=False)
    return [
        "## Agent dry-run result if available",
        "",
        f"- Highest task-success runner: `{best_runner.get('runner')}` at `{_format_percent(best_runner.get('task_success'))}` with utility `{_format_number(best_runner.get('risk_adjusted_utility'))}`." if best_runner else "- No agent dry-run task-success values were available.",
        f"- Fewest false-memory injections: `{safest_runner.get('runner')}` at `{_format_number(safest_runner.get('false_memory_injection_count'), precision=0)}`." if safest_runner else "- No agent dry-run false-memory counts were available.",
        "",
    ]



def _section_confidence_intervals(inputs: SummaryInputs) -> list[str]:
    algorithm = inputs.loaded.get("algorithm_comparison_results")
    bandit = inputs.loaded.get("bandit_replay_results")
    reward = inputs.loaded.get("reward_sensitivity")
    ablation = inputs.loaded.get("ablation_results")
    algorithm_ci = len(_safe_get(algorithm, "ci") or []) if isinstance(algorithm, Mapping) else 0
    reward_ci = len(_safe_get(reward, "diagnostics", "metric_ci_over_grid") or []) if isinstance(reward, Mapping) else 0
    ablation_ci = len(_safe_get(ablation, "ci") or []) if isinstance(ablation, Mapping) else 0
    bandit_rows = _artifact_results(bandit)
    ci_formatted = sum(1 for row in bandit_rows if isinstance(row.get("cumulative_reward"), str) and "[" in str(row.get("cumulative_reward")))
    return [
        "## Statistical confidence intervals",
        "",
        f"- Algorithm comparison CI rows: `{algorithm_ci}` (95% bootstrap CI when present)." if algorithm_ci else "- Algorithm comparison CIs unavailable.",
        f"- Bandit replay summary rows with inline mean[CI] formatting: `{ci_formatted}`." if ci_formatted else "- Bandit replay inline CIs unavailable.",
        f"- Reward-sensitivity metric-CI summaries: `{reward_ci}`." if reward_ci else "- Reward-sensitivity CI summaries unavailable.",
        f"- Ablation CI rows: `{ablation_ci}`." if ablation_ci else "- Ablation CI rows unavailable.",
        "- Retrieval, paraphrase, hard-negative, abstention, and context-budget sections remain point-estimate summaries unless separate CI artifacts are added.",
        "",
    ]



def _section_limitations(inputs: SummaryInputs) -> list[str]:
    limitation_values: list[str] = []
    for key in ("algorithm_comparison_results", "bandit_replay_results", "reward_sensitivity", "ablation_results"):
        payload = inputs.loaded.get(key)
        if isinstance(payload, Mapping):
            text = str(payload.get("offline_limitation", "")).strip()
            if text and text not in limitation_values:
                limitation_values.append(text)
    reward = inputs.loaded.get("reward_sensitivity")
    reward_design_limitation = _safe_get(reward, "diagnostics", "reward_design_limitation") if isinstance(reward, Mapping) else None
    if isinstance(reward_design_limitation, str) and reward_design_limitation and reward_design_limitation not in limitation_values:
        limitation_values.append(reward_design_limitation)
    lines = ["## Limitations", ""]
    if inputs.missing:
        lines.append(f"- {_group_missing_labels(inputs)}")
    else:
        lines.append("- No required artifact files were missing at summary time.")
    if inputs.run_attempts:
        for attempt in inputs.run_attempts:
            artifact_labels = ", ".join(attempt.artifacts)
            lines.append(
                f"- --run-missing {attempt.status} for `{attempt.script or 'unconfigured'}` covering {artifact_labels}: {attempt.details or 'no details'}"
            )
    if limitation_values:
        lines.extend(f"- {text}" for text in limitation_values)
    else:
        lines.append("- Offline-proxy limitations were not available from the loaded artifacts.")
    lines.append("")
    return lines



def _section_repro_commands() -> list[str]:
    return [
        "## Reproducibility commands",
        "",
        "```bash",
        *REPRODUCIBILITY_COMMANDS,
        "```",
        "",
    ]



def build_summary_lines(inputs: SummaryInputs) -> list[str]:
    lines: list[str] = [
        "# Paper Results Summary",
        "",
        "## Paper title",
        "",
        PAPER_TITLE,
        "",
        f"- {_group_missing_labels(inputs)}",
    ]
    if inputs.run_attempts:
        lines.append("- `--run-missing` attempts:")
        for attempt in inputs.run_attempts:
            lines.append(
                f"  - `{attempt.script or 'unconfigured'}` → {attempt.status} for {', '.join(attempt.artifacts)} ({attempt.details or 'no details'})."
            )
    lines.extend(["", *_section_dataset_summary(inputs), *_section_benchmark_scale(inputs), *_section_main_retrieval(inputs), *_section_paraphrase(inputs), *_section_hard_negative(inputs), *_section_abstention(inputs), *_section_algorithm_comparison(inputs), *_section_feedback_adaptation(inputs), *_section_reward_sensitivity(inputs), *_section_ablation(inputs), *_section_context_budget(inputs), *_section_agent_eval(inputs), *_section_confidence_intervals(inputs), *_section_limitations(inputs), *_section_repro_commands()])
    return lines



def generate_paper_report(
    results_dir: str | Path = DEFAULT_RESULTS_DIR,
    output_path: str | Path | None = None,
    *,
    run_missing: bool = False,
) -> dict[str, Any]:
    directory = Path(results_dir)
    target = Path(output_path) if output_path is not None else directory / DEFAULT_OUTPUT_NAME
    inputs = load_summary_inputs(directory, run_missing=run_missing)
    lines = build_summary_lines(inputs)
    ensure_dir(target.parent)
    target.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return {
        "output_path": str(target),
        "missing": dict(inputs.missing),
        "available_files": dict(inputs.available_files),
        "run_attempts": [asdict(attempt) for attempt in inputs.run_attempts],
    }



def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate PAPER_RESULTS_SUMMARY.md from paper experiment outputs.")
    parser.add_argument("--results-dir", default=str(DEFAULT_RESULTS_DIR), help="Directory containing paper result artifacts.")
    parser.add_argument("--output-dir", default="", help="Alias for --results-dir used by paper-stage prompts.")
    parser.add_argument("--output", default="", help="Optional explicit Markdown output path.")
    parser.add_argument("--run-missing", action="store_true", help="Best-effort run missing experiments before summarizing.")
    return parser



def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    output = str(args.output).strip() or None
    results_dir = str(args.output_dir).strip() or str(args.results_dir)
    result = generate_paper_report(results_dir, output, run_missing=bool(args.run_missing))
    print(f"Wrote summary to {result['output_path']}")
    if result["missing"]:
        missing_list = ", ".join(sorted(result["missing"].values()))
        print(f"Missing inputs remained: {missing_list}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
