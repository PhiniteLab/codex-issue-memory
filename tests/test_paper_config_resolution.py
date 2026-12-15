"""A missing paper/RL config must fail loudly, never fall back to built-in defaults.

The default config paths (``configs/rl``, ``configs/paper/default.json``) are
relative to the working directory. Run from another directory they used to be
absent, the loaders returned ``{}``, and the experiments ran on built-in defaults:
exit code 0 and different published numbers. These tests pin the loud failure and
leave the default values (and so every output byte from the repository root)
untouched; ``test_paper_smoke_reproduction.py`` pins the bytes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from experiments.run_algorithm_comparison import (
    evaluate_algorithm_comparison,
    load_json_config,
    load_method_configs,
)
from experiments.run_retrieval_eval import load_config

ROOT = Path(__file__).resolve().parents[1]
SEED_DATA = ROOT / "data" / "paper_seed"

# Every paper step that reads a config, with only the config arguments left at
# their defaults (data and output directories are explicit and absolute).
CONFIG_STEPS = [
    ("retrieval", "--seed", "0"),
    ("paraphrase", "--seed", "0"),
    ("hard-negative", "--seed", "0"),
    ("abstention", "--seed", "0"),
    ("algorithm-comparison", "--seeds", "0"),
    ("bandit", "--seeds", "0"),
    ("reward-sensitivity", "--seeds", "0"),
    ("ablation", "--seeds", "0"),
]


def _paper_cli(step: tuple[str, ...], out_dir: Path, cwd: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    argv = [
        sys.executable,
        "-m",
        "codex_issue_memory.paper_cli",
        step[0],
        "--data-dir",
        str(SEED_DATA),
        "--output-dir",
        str(out_dir),
        *step[1:],
        *extra,
    ]
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize("step", CONFIG_STEPS, ids=[step[0] for step in CONFIG_STEPS])
def test_default_config_from_foreign_cwd_fails_and_writes_nothing(step: tuple[str, ...], tmp_path: Path) -> None:
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    out_dir = tmp_path / "reports"

    proc = _paper_cli(step, out_dir, cwd)

    assert proc.returncode != 0, f"{step[0]} exited 0 without its configs:\n{proc.stdout[-500:]}"
    assert "not found" in proc.stderr
    assert str(cwd / "configs") in proc.stderr, proc.stderr[-800:]
    assert not out_dir.exists() or not any(out_dir.iterdir())


def test_explicit_missing_config_dir_fails(tmp_path: Path) -> None:
    missing = tmp_path / "no_such_dir"

    proc = _paper_cli(("algorithm-comparison", "--seeds", "0"), tmp_path / "reports", ROOT, "--config-dir", str(missing))

    assert proc.returncode != 0
    assert str(missing) in proc.stderr
    assert not (tmp_path / "reports").exists()


def test_explicit_missing_paper_config_fails(tmp_path: Path) -> None:
    missing = tmp_path / "no_such.json"

    proc = _paper_cli(("retrieval", "--seed", "0"), tmp_path / "reports", ROOT, "--config", str(missing))

    assert proc.returncode != 0
    assert str(missing) in proc.stderr
    assert not (tmp_path / "reports").exists()


def test_loaders_accept_none_and_reject_missing_paths(tmp_path: Path) -> None:
    assert load_json_config(None) == {}
    assert load_config(None) == {}

    existing = tmp_path / "ok.json"
    existing.write_text(json.dumps({"a": 1}), encoding="utf-8")
    assert load_json_config(existing) == {"a": 1}
    assert load_config(existing) == {"a": 1}

    with pytest.raises(FileNotFoundError, match="no_such.json"):
        load_json_config(tmp_path / "no_such.json")
    with pytest.raises(FileNotFoundError, match="no_such.json"):
        load_config(tmp_path / "no_such.json")
    with pytest.raises(FileNotFoundError, match="no_such_dir"):
        load_method_configs(tmp_path / "no_such_dir")


def test_empty_config_dir_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="no \\*.json files"):
        load_method_configs(tmp_path)


def test_config_dir_without_a_requested_methods_file_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "reward_default.json").write_text(json.dumps({"method_name": "reward_default"}), encoding="utf-8")

    with pytest.raises(FileNotFoundError, match="full_rscb_mc"):
        evaluate_algorithm_comparison(SEED_DATA, tmp_path, seeds=[0])


def test_committed_configs_cover_every_compared_method() -> None:
    configs = load_method_configs(ROOT / "configs" / "rl")

    comparison = evaluate_algorithm_comparison(SEED_DATA, ROOT / "configs" / "rl", seeds=[0])

    assert "reward_default" in configs
    assert comparison["methods"]


# The three steps that used to fall back to the default config when the directory
# existed but lacked a requested method's file: (step, file removed, name the error must carry).
PARTIAL_DIR_CASES = [
    (("bandit", "--seeds", "0"), "thompson", "thompson"),
    (("bandit", "--seeds", "0"), "reward_default", "reward_default"),
    (("ablation", "--seeds", "0"), "risk_sensitive_thompson", "risk_sensitive_thompson"),
    (("ablation", "--seeds", "0"), "full_rscb_mc", "full_rscb_mc"),
    (("ablation", "--seeds", "0"), "reward_default", "static_hybrid"),
    (("reward-sensitivity", "--seeds", "0"), "full_rscb_mc", "full_rscb_mc"),
]


@pytest.mark.parametrize(
    ("step", "removed", "named"),
    PARTIAL_DIR_CASES,
    ids=[f"{step[0]}-without-{removed}" for step, removed, _ in PARTIAL_DIR_CASES],
)
def test_partial_config_dir_fails_for_bandit_ablation_and_reward_sensitivity(
    step: tuple[str, ...], removed: str, named: str, tmp_path: Path
) -> None:
    scratch = tmp_path / "rl"
    shutil.copytree(ROOT / "configs" / "rl", scratch)
    (scratch / f"{removed}.json").unlink()
    out_dir = tmp_path / "reports"

    proc = _paper_cli(step, out_dir, ROOT, "--config-dir", str(scratch))

    assert proc.returncode != 0, f"{step[0]} exited 0 without {removed}.json:\n{proc.stdout[-500:]}"
    assert "no config for method(s)" in proc.stderr and named in proc.stderr, proc.stderr[-800:]
    assert str(scratch) in proc.stderr
    assert not out_dir.exists() or not any(out_dir.iterdir())
