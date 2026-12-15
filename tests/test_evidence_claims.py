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
* ``calc[name]``: a quantity computed here (``upper95_pct(0,n)``,
  ``identical_seed_rows``, ``events_times_passes``);
* ``test[name]``: the named test function exists in ``source`` (the value is
  ``present``). This does NOT run the test: it only stops the page from citing a
  test that was renamed or removed. The suite runs the test and asserts its value;
* ``target[name]``: the Makefile defines the target (the value is ``present``).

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
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from experiments import run_hot_path_timing as timing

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


def _calc(name: str, out_dir: Path) -> float:
    upper = re.fullmatch(r"upper95_pct\(0,(\d+)\)", name)
    if upper:  # exact one-sided 95 % upper bound for 0 events in n
        return round(100 * (1 - 0.05 ** (1 / int(upper[1]))), 1)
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
