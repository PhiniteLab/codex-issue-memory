"""The ``report`` step reads only the files the pipeline writes.

``reward_sensitivity_results.json`` is a name no pipeline step writes. The report used to
prefer it over the ``reward_sensitivity.json`` that the reward-sensitivity step writes, so a
stale file of that name in the output directory turned the reward-sensitivity section of
``PAPER_RESULTS_SUMMARY.md`` into "unavailable" with exit code 0 and one of the 42 published
files changed. The published files in ``data/paper_published/reports_paper`` are the inputs here,
so the test needs no pipeline run.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from experiments import plot_paper_results as plots

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED = ROOT / "data" / "paper_published" / "reports_paper"
STALE = '{"stale": true, "rows": []}'


def _report(results_dir: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(
        [sys.executable, "-m", "codex_issue_memory.paper_cli", "report", "--results-dir", str(results_dir)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _summary_sha(results_dir: Path) -> str:
    return hashlib.sha256((results_dir / "PAPER_RESULTS_SUMMARY.md").read_bytes()).hexdigest()


def test_a_stale_reward_sensitivity_results_file_does_not_change_the_summary(tmp_path: Path) -> None:
    control, stale = tmp_path / "control", tmp_path / "stale"
    shutil.copytree(PUBLISHED, control)
    shutil.copytree(PUBLISHED, stale)
    (stale / "reward_sensitivity_results.json").write_text(STALE, encoding="utf-8")
    published_sha = _summary_sha(PUBLISHED)

    assert _report(control).returncode == 0
    assert _report(stale).returncode == 0

    assert _summary_sha(control) == published_sha, "the report from the published inputs differs from the published file"
    assert _summary_sha(stale) == published_sha, "a stale reward_sensitivity_results.json changed the summary"


def test_the_plot_step_ignores_that_stale_file_too(tmp_path: Path) -> None:
    (tmp_path / "reward_sensitivity_results.json").write_text(STALE, encoding="utf-8")

    assert "reward_sensitivity" not in plots._load_inputs(tmp_path)  # pyright: ignore[reportPrivateUsage]

    shutil.copy(PUBLISHED / "reward_sensitivity.json", tmp_path / "reward_sensitivity.json")
    loaded = plots._load_inputs(tmp_path)  # pyright: ignore[reportPrivateUsage]
    assert loaded["reward_sensitivity"] != {"stale": True, "rows": []}
