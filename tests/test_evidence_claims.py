"""Re-check the numbers on ``docs/paper/EVIDENCE.md`` against regenerated output.

The page ends with a table of claims::

    | claim-id | value | source | locator | command |

``source`` is a file. A bare result-file name (``abstention_results.csv``) is read
from the output regenerated here; any other path is read from the repository.
``locator`` says how to read the value:

* ``csv[col=val,col=val].column``: one row of a CSV, one column; a cell such as
  ``25.000 [25.000, 25.000]`` is compared by its leading number unless the claimed
  value itself contains a bracket;
* ``json[a.b.c]``: a dotted path into a JSON file;
* ``jsonlen[key]``: the length of the list or object under a top-level key;
* ``lines``: the number of non-empty lines of a file;
* ``filecount``: the number of files in the directory named by ``source``;
* ``calc[name]``: a quantity computed here, either from the regenerated output
  (``upper95_pct(0,n)``, ``identical_seed_rows``, ``seed_sum(method,column)``,
  ``wrong_abstention_pct``) or by the helper of the test that pins it
  (``fp_capable_events``, ``policy_values_differing``, ``bypass(key)``,
  ``live_bypass(key)``, ``reversed(key)``, ``shadow(path)``, ``seed_dependent_methods`` and the like:
  the same function the pinning test asserts on, so page and test cannot disagree);
* ``test[name]``: the named test function exists in ``source`` (the value is
  ``present``). This does NOT run the test: it only stops the page from citing a
  test that was renamed or removed. The suite runs the test and asserts its value;
* ``target[name]``: the Makefile defines the target (the value is ``present``).

Two more checks keep the prose honest. ``test_the_policy_value_table_matches_the_configs``
reads the table of section 2 and compares every value with the two config files.
``test_every_number_in_the_prose_has_a_claim`` finds every number in the prose of the
page: it must be the value of a row of a table, or be listed in ``UNPINNED`` below with
the reason no check can back it. That test is a necessary condition (a number equal to
some other row's value passes); the rows themselves are the check.

The result files are regenerated into a temporary directory by the same
``issue-memory-paper`` steps as ``make paper-all-smoke`` (only the four steps the
table reads), run from the repository root. Nothing is written into the checkout.
The 42-file byte comparison is ``test_paper_smoke_reproduction.py``; here every
regenerated file that is in that manifest is compared as well, so a table value
cannot come from output that differs from the published files.
"""

from __future__ import annotations

import ast
import csv
import functools
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
import test_benchmark_semantics as semantics
import test_hot_path_timing as live

from codex_issue_memory.rl.replay import load_replay_events
from experiments import run_hot_path_timing as timing
from experiments.run_algorithm_comparison import METHODS, load_method_configs

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "paper" / "EVIDENCE.md"
MANIFEST = ROOT / "tests" / "fixtures" / "paper_smoke_sha256.json"
COMMITTED_SEED = ROOT / "data" / "paper_seed"
HEADER = ("claim-id", "value", "source", "locator", "command")


def _read_table() -> list[dict[str, str]]:
    lines = PAGE.read_text(encoding="utf-8").splitlines()
    start = next(
        (i for i, line in enumerate(lines) if tuple(_cells(line)) == HEADER),
        None,
    )
    assert start is not None, "claims table header not found in EVIDENCE.md"
    rows: list[dict[str, str]] = []
    for line in lines[start + 2 :]:  # skip the separator row
        if not line.startswith("|"):
            break
        cells = _cells(line)
        assert len(cells) == len(HEADER), f"row has {len(cells)} cells: {line}"
        rows.append(dict(zip(HEADER, cells, strict=True)))
    return rows


def _cells(line: str) -> list[str]:
    return [cell.strip().strip("`") for cell in line.strip().strip("|").split("|")]


ROWS = _read_table()


def _steps(seed_dir: Path, out_dir: Path) -> list[list[str]]:
    data = ["--data-dir", str(seed_dir)]
    out = ["--output-dir", str(out_dir)]
    return [
        ["build-smoke", "--seed", "0", "--output-dir", str(seed_dir)],
        ["hard-negative", *data, *out, "--seed", "0"],
        ["abstention", *data, *out, "--seed", "0"],
        ["algorithm-comparison", *data, *out, "--seeds", "0,1"],
    ]


@pytest.fixture(scope="module")
def regenerated(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    base = tmp_path_factory.mktemp("evidence_claims")
    seed_dir, out_dir = base / "seed", base / "reports"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    for step in _steps(seed_dir, out_dir):
        proc = subprocess.run(
            [sys.executable, "-m", "codex_issue_memory.paper_cli", *step],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"issue-memory-paper {step[0]} exited {proc.returncode}\n{proc.stderr[-2000:]}"
    return seed_dir, out_dir


def _source_path(source: str, out_dir: Path) -> Path:
    path = ROOT / source
    return path if path.exists() else out_dir / source


def _number(text: str) -> float | None:
    match = re.match(r"^\s*(-?\d+(?:\.\d+)?)", text)
    return float(match.group(1)) if match else None


def _agree(value: str, found: Any) -> bool:
    """Compare a claimed value (text on the page) with what the source holds."""
    if isinstance(found, bool):
        return value == ("true" if found else "false")
    text = str(found)
    if "[" in value:  # the whole "mean [lo, hi]" cell
        return value == text
    claimed, actual = _number(value), _number(text) if not isinstance(found, int | float) else float(found)
    if claimed is not None and actual is not None and re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        return abs(claimed - actual) < 1e-9
    return value == text


def _csv_cell(path: Path, locator: str) -> str:
    match = re.fullmatch(r"csv\[(?P<sel>[^\]]*)\]\.(?P<col>\w+)", locator)
    assert match, f"bad csv locator: {locator}"
    selector = dict(part.split("=", 1) for part in match["sel"].split(","))
    with path.open(newline="", encoding="utf-8") as handle:
        hits = [row for row in csv.DictReader(handle) if all(row.get(k) == v for k, v in selector.items())]
    assert len(hits) == 1, f"{locator}: {len(hits)} rows match in {path.name}"
    assert match["col"] in hits[0], f"{locator}: no column {match['col']} in {path.name}"
    return hits[0][match["col"]]


def _json_value(path: Path, key_path: str) -> Any:
    node: Any = json.loads(path.read_text(encoding="utf-8"))
    for key in key_path.split("."):
        assert isinstance(node, dict) and key in node, f"{key_path}: missing {key} in {path.name}"
        node = node[key]
    return node


@functools.cache
def _replay_facts() -> dict[str, float]:
    """Numbers computed by the helpers of the tests that pin them (replay, live-200, shadow mode)."""
    events = load_replay_events(COMMITTED_SEED / "feedback_replay.jsonl")
    configs = load_method_configs(ROOT / "configs" / "rl")
    facts: dict[str, float] = {}
    capable = semantics.fp_capable_events(events)
    facts["fp_capable_events"], facts["fp_incapable_events"] = len(capable), len(events) - len(capable)
    facts["policy_values_differing"] = len(semantics.constructed_policy_diff(configs))
    facts["policy_keys_differing"] = len(semantics.raw_policy_key_diff(configs))
    dependent = semantics.seed_dependent_methods(events, configs)
    facts["seeds_checked"] = len(semantics.SEEDS_CHECKED)
    facts["seed_dependent_methods"] = len(dependent)
    facts["seed_invariant_methods"] = len(METHODS) - len(dependent)
    facts["methods_count"] = len(METHODS)
    with tempfile.TemporaryDirectory() as scratch:
        facts.update({f"bypass({k})": v for k, v in semantics.bypass_facts(events, configs, Path(scratch)).items()})
    facts.update({f"reversed({k})": v for k, v in semantics.reversed_order_facts(events, configs).items()})
    reasons = semantics.shadow_reason_counts(events)
    facts["shadow(score)"] = reasons["risk-sensitive-contextual-score"]
    facts["shadow(abstention)"] = reasons["contextual-safety-abstention"]
    facts["shadow(trusted)"] = reasons[semantics.TRUSTED_REASON]
    live_configs = {m: configs.get(m, configs["reward_default"]) for m in METHODS}
    with tempfile.TemporaryDirectory() as scratch:
        facts.update({f"live_bypass({k})": v for k, v in live.live_bypass_facts(events, live_configs, Path(scratch)).items()})
    facts["live_passes"] = timing.PASSES
    return facts


def _csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _calc(name: str, out_dir: Path) -> float:
    upper = re.fullmatch(r"upper95_pct\(0,(\d+)\)", name)
    if upper:  # exact one-sided 95 % upper bound for 0 events in n
        return round(100 * (1 - 0.05 ** (1 / int(upper[1]))), 1)
    seed_sum = re.fullmatch(r"seed_sum\((\w+),(\w+)\)", name)
    if seed_sum:  # one column of one method, summed over the seeds of the by-seed file
        rows = _csv_rows(out_dir / "algorithm_comparison_by_seed.csv")
        return sum(float(r[seed_sum[2]]) for r in rows if r["method"] == seed_sum[1])
    if name == "wrong_abstention_pct":
        rows = [r for r in _csv_rows(out_dir / "abstention_results.csv") if r["method"] == "full_rscb_mc"]
        assert len(rows) == 1
        return round(100 * float(rows[0]["wrong_abstention_rate"]), 1)
    if name in _replay_facts():
        return _replay_facts()[name]
    if re.fullmatch(r"(bypass|live_bypass|shadow|reversed)\(\w+\)", name):
        return _replay_facts()[name]
    if name == "identical_seed_rows":
        with (out_dir / "algorithm_comparison_by_seed.csv").open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        by_method: dict[str, list[tuple[tuple[str, str], ...]]] = {}
        for row in rows:
            rest = tuple(sorted((k, v) for k, v in row.items() if k != "seed"))
            by_method.setdefault(row["method"], []).append(rest)
        assert {len(v) for v in by_method.values()} == {2}, "expected exactly seeds 0 and 1 per method"
        return float(sum(1 for runs in by_method.values() if runs[0] == runs[1]))
    if name == "events_times_passes":
        events = (COMMITTED_SEED / "feedback_replay.jsonl").read_text(encoding="utf-8").splitlines()
        return float(len([e for e in events if e.strip()]) * timing.PASSES)
    raise AssertionError(f"unknown calc: {name}")


def _check(row: dict[str, str], out_dir: Path) -> None:
    locator, value = row["locator"], row["value"]
    source = _source_path(row["source"], out_dir) if row["source"] != "none" else None
    kind = locator.split("[", 1)[0]
    if kind == "calc":
        found: Any = _calc(locator[len("calc[") : -1], out_dir)
    else:
        assert source is not None and source.exists(), f"{row['claim-id']}: source {row['source']} not found"
        if kind == "csv":
            found = _csv_cell(source, locator)
        elif kind == "json":
            found = _json_value(source, locator[len("json[") : -1])
        elif kind == "jsonlen":
            found = len(_json_value(source, locator[len("jsonlen[") : -1]))
        elif locator == "filecount":
            found = len([p for p in source.iterdir() if p.is_file()])
        elif locator == "lines":
            found = len([ln for ln in source.read_text(encoding="utf-8").splitlines() if ln.strip()])
        elif kind == "test":
            name = locator[len("test[") : -1]
            tree = ast.parse(source.read_text(encoding="utf-8"))
            names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
            assert name in names, f"{row['claim-id']}: {name} is not defined in {row['source']}"
            found = "present"
        elif kind == "target":
            name = locator[len("target[") : -1]
            lines = source.read_text(encoding="utf-8").splitlines()
            assert f"{name}:" in lines, f"{row['claim-id']}: Makefile has no target {name}"
            found = "present"
        else:
            raise AssertionError(f"{row['claim-id']}: unknown locator {locator}")
    assert _agree(value, found), f"{row['claim-id']}: page says {value!r}, source holds {found!r} ({locator})"


def test_claims_table_is_well_formed() -> None:
    ids = [row["claim-id"] for row in ROWS]
    assert len(ids) >= 40 and len(set(ids)) == len(ids)
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8").splitlines()
    for row in ROWS:
        assert all(row.values()), row
        command = row["command"]
        if command.startswith("make "):
            assert f"{command.split()[1]}:" in makefile, f"{row['claim-id']}: no target for {command!r}"


@pytest.mark.parametrize("row", ROWS, ids=[row["claim-id"] for row in ROWS])
def test_value_on_the_page_matches_its_source(row: dict[str, str], regenerated: tuple[Path, Path]) -> None:
    _check(row, regenerated[1])


def test_regenerated_files_equal_the_published_manifest(regenerated: tuple[Path, Path]) -> None:
    _, out_dir = regenerated
    expected: dict[str, str] = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    produced = [name for name in expected if (out_dir / name).is_file()]
    assert len(produced) >= 11, produced  # 3 abstention + 3 hard-negative + 5 algorithm-comparison
    differing = [
        name for name in produced if hashlib.sha256((out_dir / name).read_bytes()).hexdigest() != expected[name]
    ]
    assert not differing, differing


def test_regenerated_seed_data_equals_the_committed_data(regenerated: tuple[Path, Path]) -> None:
    seed_dir, _ = regenerated
    for path in sorted(COMMITTED_SEED.iterdir()):
        if path.is_file():
            assert (seed_dir / path.name).read_bytes() == path.read_bytes(), path.name


# --- the table of section 2 and the numbers in the prose ---------------------------------------

POLICY_TABLE_HEADER = ("Value", "full_rscb_mc", "risk_sensitive_thompson")

# Numbers in the prose that no row can back, and why. A number may be listed here only with a
# reason; the test below fails when an entry no longer occurs on the page.
UNPINNED: dict[str, str] = {
    "18": "a count measured once on the tree before the config check existed; it can be regenerated from that tree, but no test of this tree runs it",
    "331.466": "the p95 latency reported in the paper; the script that produced it is not in this repository (section 8 of the page)",
}


def _page_lines() -> list[str]:
    return PAGE.read_text(encoding="utf-8").splitlines()


def _policy_table_rows() -> list[list[str]]:
    lines = _page_lines()
    start = next(i for i, line in enumerate(lines) if tuple(_cells(line)) == POLICY_TABLE_HEADER)
    rows: list[list[str]] = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        rows.append([cell.replace("`", "") for cell in _cells(line)])
    return rows


def test_the_policy_value_table_matches_the_configs() -> None:
    configs = load_method_configs(ROOT / "configs" / "rl")
    rows = _policy_table_rows()
    assert {row[0] for row in rows} == set(semantics.EXPECTED_POLICY_DIFF) | {"reward gamma"}
    for key, full, baseline in rows:
        section, name = ("reward_parameters", "gamma") if key == "reward gamma" else ("policy_parameters", key)
        found = (
            configs[semantics.FULL][section][name],
            configs[semantics.BASELINE][section][name],
        )
        assert (float(full), float(baseline)) == pytest.approx(found), f"{key}: page says {full}/{baseline}, configs {found}"


NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")


def _numbers(text: str) -> list[str]:
    return NUMBER.findall(text)


def _prose_numbers() -> list[str]:
    """Numbers of the prose: not in a table, a heading, a code span, a section reference or an id."""
    prose = [line for line in _page_lines() if line.strip() and not line.startswith(("|", "#"))]
    text = re.sub(r"`[^`]*`", "", "\n".join(prose))
    text = re.sub(r"\b(?:section|sections|Algorithm)s? \d+\b|arXiv:\S+|\([^)]*\.md[^)]*\)", "", text, flags=re.IGNORECASE)
    return _numbers(text)


def _table_values() -> set[float]:
    values = [row["value"] for row in ROWS] + [cell for row in _policy_table_rows() for cell in row[1:]]
    return {float(token) for value in values for token in _numbers(value)}


def test_every_number_in_the_prose_has_a_claim() -> None:
    backed = _table_values()
    prose = _prose_numbers()
    unbacked = sorted({token for token in prose if float(token) not in backed and token not in UNPINNED})
    assert not unbacked, f"numbers in the prose that no table row holds: {unbacked}"
    stale = sorted(token for token in UNPINNED if token not in prose)
    assert not stale, f"UNPINNED entries that no longer occur on the page: {stale}"
    assert all(UNPINNED.values()), "every UNPINNED entry needs its reason"
