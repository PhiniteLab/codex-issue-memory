"""Reproduction check of the smoke paper pipeline.

Runs the same ``issue-memory-paper`` steps as ``make paper-all-smoke`` with every
output (seed data and result files) redirected into a temporary directory, then
compares the regenerated files with the golden sha256 manifest and with the
committed ``data/paper_seed``. Nothing is written into the repository tree.

The ``plots`` step is left out: its report and figures need matplotlib and are
not part of the manifest.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests" / "fixtures" / "paper_smoke_sha256.json"
COMMITTED_SEED = ROOT / "data" / "paper_seed"


def _steps(seed_dir: Path, out_dir: Path) -> list[list[str]]:
    """The smoke steps of the Makefile (seed 0, seeds 0,1, 8 agent steps)."""
    data = ["--data-dir", str(seed_dir)]
    out = ["--output-dir", str(out_dir)]
    return [
        ["build-smoke", "--seed", "0", "--output-dir", str(seed_dir)],
        ["validate-data", *data, "--data-scale", "smoke"],
        ["retrieval", *data, *out, "--seed", "0"],
        ["paraphrase", *data, *out, "--seed", "0"],
        ["hard-negative", *data, *out, "--seed", "0"],
        ["abstention", *data, *out, "--seed", "0"],
        ["algorithm-comparison", *data, *out, "--seeds", "0,1"],
        ["bandit", *data, *out, "--seeds", "0,1"],
        ["reward-sensitivity", *data, *out, "--seeds", "0,1"],
        ["ablation", *data, *out, "--seeds", "0,1"],
        ["context-budget", *data, *out, "--seed", "0"],
        ["agent-dry-run", *data, *out, "--seed", "0", "--max-steps", "8"],
        ["report", *out],
    ]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def regenerated(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    base = tmp_path_factory.mktemp("paper_smoke")
    seed_dir = base / "seed"
    out_dir = base / "reports"
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for step in _steps(seed_dir, out_dir):
        proc = subprocess.run(
            [sys.executable, "-m", "codex_issue_memory.paper_cli", *step],
            cwd=ROOT,  # the experiments read configs/rl relative to the cwd
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, (
            f"issue-memory-paper {step[0]} exited {proc.returncode}\n{proc.stderr[-2000:]}"
        )
    return seed_dir, out_dir


def test_smoke_results_match_golden_manifest(regenerated: tuple[Path, Path]) -> None:
    _, out_dir = regenerated
    expected: dict[str, str] = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    assert expected, "golden manifest is empty"

    problems: list[str] = []
    for name, digest in expected.items():
        path = out_dir / name
        if not path.is_file():
            problems.append(f"{name}: not regenerated")
        elif _sha256(path) != digest:
            problems.append(f"{name}: sha256 differs from the golden manifest")

    assert not problems, (
        f"first differing file: {problems[0]} "
        f"({len(problems)} of {len(expected)} manifest files differ)\n" + "\n".join(problems)
    )


def test_regenerated_seed_data_equals_committed(regenerated: tuple[Path, Path]) -> None:
    seed_dir, _ = regenerated
    committed = sorted(p.name for p in COMMITTED_SEED.iterdir() if p.is_file())
    regenerated_names = sorted(p.name for p in seed_dir.iterdir() if p.is_file())
    assert regenerated_names == committed

    for name in committed:
        assert (seed_dir / name).read_bytes() == (COMMITTED_SEED / name).read_bytes(), (
            f"data/paper_seed/{name} differs from the regenerated copy"
        )
