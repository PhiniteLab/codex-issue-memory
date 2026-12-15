"""The live-200 count reconstruction and the hot-path timing report.

The published live-200 table recorded counts and latencies. The counts are
recoverable: 5 passes over the 40 smoke replay events, one policy per method with
online updates across passes, seed 0. The latencies are not, so
``experiments/run_hot_path_timing.py`` measures them anew. These tests pin the
counts against ``tests/fixtures/live_200_published_counts.json`` and the SHAPE of
the timing report; they assert no latency value and no ordering of methods.
"""

from __future__ import annotations

import getpass
import json
import platform
import re
import shutil
import socket
from pathlib import Path
from typing import Any

import pytest

from codex_issue_memory.rl.replay import load_replay_events
from experiments import run_hot_path_timing as timing
from experiments.run_algorithm_comparison import METHODS, load_method_configs, replay_algorithm

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "configs" / "rl"
DATA_DIR = ROOT / "data" / "paper_seed"
FIXTURE = ROOT / "tests" / "fixtures" / "live_200_published_counts.json"
MANIFEST = ROOT / "tests" / "fixtures" / "paper_smoke_sha256.json"

INT_FIELDS = (
    "success_count",
    "false_positive_count",
    "abstention_count",
    "safe_abstention_count",
    "correct_abstention_count",
    "wrong_abstention_count",
    "live_cases",
)
FLOAT_FIELDS = (
    "success_rate",
    "false_positive_rate",
    "abstention_rate",
    "safe_abstention_rate",
    "correct_abstention_rate",
    "average_reward",
    "cumulative_reward",
    "mean_token_cost",
)


@pytest.fixture(scope="module")
def published() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def events() -> list[dict[str, Any]]:
    return load_replay_events(DATA_DIR / "feedback_replay.jsonl")


@pytest.fixture(scope="module")
def configs() -> dict[str, dict[str, Any]]:
    loaded = load_method_configs(CONFIG_DIR)
    return {method: loaded.get(method, loaded["reward_default"]) for method in METHODS}


def _reconstruct(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], method: str, passes: int
) -> dict[str, Any]:
    stream = timing.build_stream(events, passes)
    return replay_algorithm(method, stream, configs[method], seed=0)


# --- count reconstruction ----------------------------------------------------------------------


def test_fixture_has_counts_only(published: dict[str, Any]) -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    assert set(published["methods"]) == set(METHODS)
    assert published["cases_per_method"] == 200 and published["seed"] == 0
    assert "latency" not in text and "wall_time" not in text
    assert "data_dir" not in text and "/home/" not in text


def test_five_passes_reproduce_every_published_count(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], published: dict[str, Any]
) -> None:
    assert timing.PASSES == 5 and len(events) == 40
    for method in METHODS:
        result = _reconstruct(events, configs, method, passes=5)
        metrics, row = result["metrics"], published["methods"][method]
        assert result["episode_count"] == row["live_cases"] == 200
        for name in INT_FIELDS[:-1]:
            assert int(metrics[name]) == row[name], f"{method}.{name}"
        for name in FLOAT_FIELDS:
            if name == "correct_abstention_rate":  # the table divides by abstentions
                continue
            assert metrics[name] == pytest.approx(row[name], abs=1e-6), f"{method}.{name}"
        abstentions = int(metrics["abstention_count"])
        correct_rate = metrics["correct_abstention_count"] / abstentions if abstentions else 0.0
        assert correct_rate == pytest.approx(row["correct_abstention_rate"], abs=1e-6), method
        counts = timing.counts_from_result(result)
        assert counts["feedback_counts"] == row["feedback_counts"], method
        assert counts["selected_action_counts"] == row["selected_action_counts"], method
        assert all(timing.compare_counts(counts, row).values()), method


def test_four_passes_do_not_reproduce_the_published_counts(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], published: dict[str, Any]
) -> None:
    # Negative control for the line above: the reconstruction is sensitive to the pass count.
    for method in METHODS:
        counts = timing.counts_from_result(_reconstruct(events, configs, method, passes=4))
        assert not all(timing.compare_counts(counts, published["methods"][method]).values()), method


TRUSTED_REASON = "rl-trusted-contextual-injection"


def live_bypass_facts(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], scratch: Path
) -> dict[str, int]:
    """Successes and trusted-injection decisions of ``full_rscb_mc`` over the 5 x 40 stream, flag on and off."""
    method = "full_rscb_mc"

    def trusted_decisions(result: dict[str, Any]) -> int:
        return sum(episode["decision_reason"] == TRUSTED_REASON for episode in result["episodes"])

    on = _reconstruct(events, configs, method, passes=5)

    copied = scratch / "rl"
    shutil.copytree(CONFIG_DIR, copied)
    path = copied / f"{method}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["policy_parameters"]["rl_safety_bypass_enabled"] is True
    payload["policy_parameters"]["rl_safety_bypass_enabled"] = False
    path.write_text(json.dumps(payload), encoding="utf-8")
    off = _reconstruct(events, {method: load_method_configs(copied)[method]}, method, passes=5)

    baseline = _reconstruct(events, configs, "risk_sensitive_thompson", passes=5)
    return {
        "success_on": int(on["metrics"]["success_count"]),
        "trusted_on": trusted_decisions(on),
        "success_off": int(off["metrics"]["success_count"]),
        "trusted_off": trusted_decisions(off),
        "success_baseline": int(baseline["metrics"]["success_count"]),
    }


def test_live_200_lead_is_the_trusted_injection_bypass(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], tmp_path: Path
) -> None:
    # Over the 5 x 40 stream full_rscb_mc takes the trusted-injection path exactly once and has
    # 121 successes; with rl_safety_bypass_enabled false in a scratch copy of its config it takes
    # the path never and has 120, the count of risk_sensitive_thompson.
    facts = live_bypass_facts(events, configs, tmp_path)

    assert (facts["success_on"], facts["trusted_on"]) == (121, 1)
    assert (facts["success_off"], facts["trusted_off"]) == (120, 0)
    assert facts["success_off"] == facts["success_baseline"]


def test_compare_counts_flags_a_changed_field(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], published: dict[str, Any]
) -> None:
    method = "full_rscb_mc"
    counts = timing.counts_from_result(_reconstruct(events, configs, method, passes=5))
    row = json.loads(json.dumps(published["methods"][method]))
    assert all(timing.compare_counts(counts, row).values())
    row["success_count"] += 1
    row["feedback_counts"]["fix_verified"] += 1
    equal = timing.compare_counts(counts, row)
    assert [name for name, ok in equal.items() if not ok] == ["success_count", "feedback_counts"]


# --- the timing report -------------------------------------------------------------------------


@pytest.fixture(scope="module")
def report_run(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], Path, Path]:
    out_dir = tmp_path_factory.mktemp("hot_path_out")
    code = timing.main(
        [
            "--data-dir",
            str(DATA_DIR),
            "--config-dir",
            str(CONFIG_DIR),
            "--output-dir",
            str(out_dir),
            "--repeats",
            "1",
            "--machine-label",
            "label-x7q",
        ]
    )
    assert code == 0
    files = list(out_dir.iterdir())
    assert len(files) == 1
    return json.loads(files[0].read_text(encoding="utf-8")), files[0], out_dir


def test_report_schema(report_run: tuple[dict[str, Any], Path, Path]) -> None:
    report, _, _ = report_run
    assert report["schema_version"] == 1
    assert report["kind"] == "hot_path_timing"
    assert report["comparable_to_paper"] is False
    assert "Not the paper's number" in report["notice"] and "331.466" in report["notice"]

    environment = report["environment"]
    assert set(environment) == {
        "timestamp_utc",
        "date_utc",
        "machine_label",
        "platform",
        "machine",
        "cpu_model",
        "cpu_count",
        "python_implementation",
        "python_version",
        "mcp_version",
        "package_version",
        "git_commit",
        "git_dirty",
    }
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", environment["timestamp_utc"])
    assert environment["timestamp_utc"].startswith(environment["date_utc"])
    assert environment["machine_label"] == "label-x7q"
    assert environment["python_version"] == platform.python_version()
    assert isinstance(environment["cpu_model"], str) and environment["cpu_model"]
    assert isinstance(environment["mcp_version"], str) and isinstance(environment["package_version"], str)

    stream = report["stream"]
    assert (stream["events_per_pass"], stream["passes"], stream["decisions_per_method"]) == (40, 5, 200)
    assert report["timing"]["timer"] == "time.perf_counter_ns"
    assert report["timing"]["repeats"] == 1

    assert set(report["methods"]) == set(METHODS)
    for method, entry in report["methods"].items():
        assert set(entry) == {
            "counts",
            "latency_us",
            "combined_p95_us_per_repeat",
            "combined_p95_us_median_of_repeats",
            "counts_equal_to_published",
            "all_counts_equal_to_published",
        }, method
        assert entry["all_counts_equal_to_published"] is True, method
        assert set(entry["latency_us"]) == {"select", "update", "combined"}
        for summary in entry["latency_us"].values():
            assert set(summary) == {"p50_us", "p95_us", "max_us", "mean_us", "n"}
            assert summary["n"] == 200
            assert all(isinstance(summary[key], float) for key in ("p50_us", "p95_us", "max_us", "mean_us"))
        assert len(entry["combined_p95_us_per_repeat"]) == 1
        assert isinstance(entry["combined_p95_us_median_of_repeats"], float)


def test_report_contains_no_host_user_or_home_path(report_run: tuple[dict[str, Any], Path, Path]) -> None:
    _, path, out_dir = report_run
    text = path.read_text(encoding="utf-8")
    forbidden = {"/home/", "/Users/", "C:\\Users", str(ROOT), str(out_dir), str(Path.home())}
    names = {socket.gethostname(), platform.node()}
    try:
        names.add(getpass.getuser())
    except (KeyError, OSError):
        pass
    forbidden |= {name for name in names if len(name) >= 4}
    for item in sorted(forbidden):
        assert item not in text, f"report leaks {item!r}"


def test_report_name_is_not_a_manifest_file(report_run: tuple[dict[str, Any], Path, Path]) -> None:
    _, path, _ = report_run
    manifest = set(json.loads(MANIFEST.read_text(encoding="utf-8"))["files"])
    assert path.name not in manifest
    assert path.name.startswith("hot_path_timing_") and path.suffix == ".json"
    assert "label-x7q" in path.name


def test_refuses_the_paper_results_directory() -> None:
    with pytest.raises(SystemExit, match="paper results directory"):
        timing.main(["--output-dir", str(ROOT / "reports" / "paper")])


def test_missing_or_incomplete_config_directory_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="config directory not found"):
        timing.run_timing(DATA_DIR, tmp_path / "no_such_configs", repeats=1)
    partial = tmp_path / "partial"
    partial.mkdir()
    shutil.copy(CONFIG_DIR / "reward_default.json", partial)  # no config of its own for the RL rows
    with pytest.raises(SystemExit, match="missing config"):
        timing.run_timing(DATA_DIR, partial, repeats=1)
