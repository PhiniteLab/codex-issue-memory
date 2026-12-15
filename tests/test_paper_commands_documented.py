from __future__ import annotations

from pathlib import Path


PAPER_TARGETS = [
    "paper-build-smoke",
    "paper-build-full",
    "paper-validate-data",
    "paper-retrieval",
    "paper-paraphrase",
    "paper-hard-negative",
    "paper-abstention",
    "paper-algorithm-comparison",
    "paper-bandit",
    "paper-reward-sensitivity",
    "paper-ablation",
    "paper-context-budget",
    "paper-agent-dry-run",
    "paper-report",
    "paper-plots",
    "paper-all-smoke",
    "paper-all-full",
]

SMOKE_ORDER = [
    "paper-build-smoke",
    "paper-validate-data",
    "paper-retrieval",
    "paper-paraphrase",
    "paper-hard-negative",
    "paper-abstention",
    "paper-algorithm-comparison",
    "paper-bandit",
    "paper-reward-sensitivity",
    "paper-ablation",
    "paper-context-budget",
    "paper-agent-dry-run",
    "paper-report",
    "paper-plots",
]


def _read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def _target_recipe(makefile: str, target: str) -> str:
    marker = f"{target}:\n"
    assert marker in makefile, f"missing target marker: {target}"
    start = makefile.index(marker) + len(marker)
    next_target_positions = [
        makefile.index(f"\n{candidate}:\n", start) + 1
        for candidate in PAPER_TARGETS
        if candidate != target and f"\n{candidate}:\n" in makefile[start:]
    ]
    end = min(next_target_positions) if next_target_positions else len(makefile)
    return makefile[start:end]


def test_makefile_defines_all_paper_targets() -> None:
    makefile = _read("Makefile")

    for target in PAPER_TARGETS:
        recipe = _target_recipe(makefile, target)
        assert recipe.strip(), f"target has no recipe: {target}"
        assert "\t@" not in recipe, f"target should not be silent: {target}"

    assert "PYTHON ?=" in makefile
    assert "PAPER_CLI ?=" in makefile
    assert "OUTPUT_DIR ?= reports/paper" in makefile
    assert "FULL_SEEDS ?= 0,1,2,3,4,5,6,7,8,9" in makefile


def test_pyproject_exposes_issue_memory_paper_script() -> None:
    pyproject = _read("pyproject.toml")

    assert 'issue-memory-paper = "codex_issue_memory.paper_cli:main"' in pyproject


def test_paper_all_smoke_runs_targets_in_required_order() -> None:
    makefile = _read("Makefile")
    recipe = _target_recipe(makefile, "paper-all-smoke")

    positions = [recipe.index(f"$(MAKE) {target}") for target in SMOKE_ORDER]
    assert positions == sorted(positions)
    assert "DATA_DIR=data/paper_seed" in recipe
    assert "DATA_SCALE=smoke" in recipe


def test_paper_all_full_uses_full_benchmark_and_multiseed() -> None:
    makefile = _read("Makefile")
    recipe = _target_recipe(makefile, "paper-all-full")

    assert "paper-build-full" in recipe
    assert "DATA_DIR=$(FULL_DATA_DIR)" in recipe
    assert "DATA_SCALE=full" in recipe
    assert "SEEDS=$(FULL_SEEDS)" in recipe


def test_readme_and_reproducibility_document_paper_targets() -> None:
    readme = _read("README.md")
    reproducibility = _read("docs/paper/REPRODUCIBILITY.md")
    combined = readme + "\n" + reproducibility

    assert "## Paper Pipeline" in readme
    for target in PAPER_TARGETS:
        assert f"make {target}" in combined, f"target not documented: {target}"
    assert "reports/paper" in combined
    assert "no network" in combined.lower()
    assert "no live LLM calls" in combined
