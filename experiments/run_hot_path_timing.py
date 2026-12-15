"""Per-decision hot-path timing over a reconstruction of the live-200 stream.

The stream is 5 consecutive passes over the 40 events of ``feedback_replay.jsonl``
(200 decisions per method, one policy per method, online updates across passes).
Replaying it with seed 0 reproduces every non-timing number of the published
live-200 table (``tests/fixtures/live_200_published_counts.json``); the latencies of
that table cannot be reconstructed, so this script measures them anew.

``time.perf_counter_ns`` brackets ``policy.select_action`` (or its metadata
variant) and ``policy.update``; everything else in the replay loop is untimed.
The result is a NEW measurement and is not comparable to the paper's number: it
carries its own date, platform and optional machine label. It records no host
name, user name or absolute path. It is not part of ``paper-all-smoke`` and none
of its files belongs to the 42-file result manifest.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _candidate in (ROOT / "src", ROOT / "experiments"):
    if str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

import run_algorithm_comparison as rac  # noqa: E402
from codex_issue_memory import __version__ as PACKAGE_VERSION  # noqa: E402
from codex_issue_memory.rl.replay import load_replay_events  # noqa: E402

PASSES = 5
# Rows built without a config file of their own (the comparison falls back to reward_default).
STATIC_METHODS = ("lexical_only", "static_hybrid", "static_hybrid_with_abstention", "oracle_upper_bound")
PUBLISHED_COUNTS = ROOT / "tests" / "fixtures" / "live_200_published_counts.json"
MANIFEST_OUTPUT_DIR = ROOT / "reports" / "paper"
DEFAULT_OUTPUT_DIR = ROOT / "reports" / "hot_path"
SCHEMA_VERSION = 1

NOTICE = (
    "New measurement. Not the paper's number. The paper (arXiv:2604.27283 v1, live-200 "
    "table) reports p95 331.466 us for full_rscb_mc, measured by a script that was not "
    "committed, on an unrecorded machine. Only the non-timing counts of that table are "
    "reproduced by this stream (see counts_equal_to_published)."
)

COUNT_FIELDS: tuple[str, ...] = (
    "success_count",
    "false_positive_count",
    "abstention_count",
    "safe_abstention_count",
    "correct_abstention_count",
    "wrong_abstention_count",
    "live_cases",
)
FLOAT_FIELDS: tuple[str, ...] = (
    "success_rate",
    "false_positive_rate",
    "abstention_rate",
    "safe_abstention_rate",
    "correct_abstention_rate",
    "average_reward",
    "cumulative_reward",
    "mean_token_cost",
)
# The published table rounds rates to 6 decimals.
FLOAT_TOLERANCE = 1e-6


class _TimedPolicy:
    """Forward everything to the policy; time its select and update calls."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.select_ns: list[int] = []
        self.update_ns: list[int] = []

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._inner, name)
        if name in ("select_action", "select_action_with_metadata"):
            return self._timed(attribute, self.select_ns)
        return attribute

    def update(self, *args: Any, **kwargs: Any) -> Any:
        return self._timed(self._inner.update, self.update_ns)(*args, **kwargs)

    @staticmethod
    def _timed(function: Callable[..., Any], sink: list[int]) -> Callable[..., Any]:
        def call(*args: Any, **kwargs: Any) -> Any:
            start = time.perf_counter_ns()
            result = function(*args, **kwargs)
            sink.append(time.perf_counter_ns() - start)
            return result

        return call


def build_stream(events: Sequence[Mapping[str, Any]], passes: int = PASSES) -> list[Mapping[str, Any]]:
    """The live-200 reconstruction: ``passes`` consecutive passes over the replay events."""
    return list(events) * passes


def counts_from_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """The non-timing fields of one replay result, in the published table's names."""
    metrics = result["metrics"]
    counts: dict[str, Any] = {name: int(metrics[name]) for name in COUNT_FIELDS if name != "live_cases"}
    counts["live_cases"] = int(result["episode_count"])
    for name in FLOAT_FIELDS:
        counts[name] = float(metrics[name])
    # The published table divides by abstentions; the replay metric of the same name divides by
    # the events that should abstain.
    abstentions = counts["abstention_count"]
    counts["correct_abstention_rate"] = counts["correct_abstention_count"] / abstentions if abstentions else 0.0
    episodes = result["episodes"]
    feedback: dict[str, int] = {}
    actions: dict[str, int] = {}
    for episode in episodes:
        feedback[episode["derived_feedback_type"]] = feedback.get(episode["derived_feedback_type"], 0) + 1
        actions[episode["selected_action"]] = actions.get(episode["selected_action"], 0) + 1
    counts["feedback_counts"] = dict(sorted(feedback.items()))
    counts["selected_action_counts"] = dict(sorted(actions.items()))
    return counts


def compare_counts(measured: Mapping[str, Any], published: Mapping[str, Any]) -> dict[str, bool]:
    """Per-field equality of reconstructed counts and one published fixture row."""
    equal: dict[str, bool] = {}
    for name in COUNT_FIELDS:
        equal[name] = measured[name] == published[name]
    for name in FLOAT_FIELDS:
        equal[name] = abs(float(measured[name]) - float(published[name])) <= FLOAT_TOLERANCE
    for name in ("feedback_counts", "selected_action_counts"):
        equal[name] = dict(measured[name]) == dict(published[name])
    return equal


def _percentile(sorted_values: Sequence[float], percent: int) -> float:
    if len(sorted_values) < 2:
        return float(sorted_values[0])
    return statistics.quantiles(sorted_values, n=100, method="inclusive")[percent - 1]


def summarize_us(values_ns: Sequence[int]) -> dict[str, float]:
    """p50, p95, max and mean of nanosecond samples, reported in microseconds."""
    ordered = sorted(value / 1000.0 for value in values_ns)
    return {
        "p50_us": round(_percentile(ordered, 50), 3),
        "p95_us": round(_percentile(ordered, 95), 3),
        "max_us": round(ordered[-1], 3),
        "mean_us": round(statistics.fmean(ordered), 3),
        "n": len(ordered),
    }


def time_method(
    method: str,
    stream: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any],
    *,
    seed: int,
) -> tuple[dict[str, Any], list[int], list[int]]:
    """One replay of ``stream`` through ``rac.replay_algorithm`` with timed select/update."""
    original = rac.build_experiment_policy
    built: list[_TimedPolicy] = []

    def build(name: str, method_config: Mapping[str, Any], method_seed: int) -> Any:
        policy = _TimedPolicy(original(name, method_config, method_seed))
        built.append(policy)
        return policy

    with mock.patch.object(rac, "build_experiment_policy", build):
        result = rac.replay_algorithm(method, stream, config, seed=seed)
    return result, built[0].select_ns, built[0].update_ns


def _git(*args: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() if completed.returncode == 0 else None


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _mcp_version() -> str:
    try:
        return metadata.version("mcp")
    except metadata.PackageNotFoundError:
        return "not installed"


def collect_environment(machine_label: str | None) -> dict[str, Any]:
    """Date, hardware class, OS and versions. No host name, user name or absolute path."""
    now = datetime.now(timezone.utc)
    status = _git("status", "--porcelain")
    return {
        "timestamp_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "date_utc": now.strftime("%Y-%m-%d"),
        "machine_label": machine_label,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_model": _cpu_model(),
        "cpu_count": os.cpu_count(),
        "python_implementation": platform.python_implementation(),
        "python_version": platform.python_version(),
        "mcp_version": _mcp_version(),
        "package_version": PACKAGE_VERSION,
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": None if status is None else bool(status),
    }


def _load_published() -> Mapping[str, Any] | None:
    if not PUBLISHED_COUNTS.is_file():
        return None
    methods = json.loads(PUBLISHED_COUNTS.read_text(encoding="utf-8")).get("methods")
    return methods if isinstance(methods, dict) else None


def _load_configs(config_dir: Path) -> dict[str, dict[str, Any]]:
    """Method name -> config; the oracle and static rows use ``reward_default`` as in the comparison."""
    if not Path(config_dir).is_dir():
        raise SystemExit(f"config directory not found: {config_dir}")
    configs = rac.load_method_configs(config_dir)
    own_config = [method for method in rac.METHODS if method not in STATIC_METHODS]
    missing = [name for name in ("reward_default", *own_config) if name not in configs]
    if missing:
        raise SystemExit(f"missing config(s) {missing} in {config_dir}")
    return {method: configs.get(method, configs["reward_default"]) for method in rac.METHODS}


def run_timing(
    data_dir: Path,
    config_dir: Path,
    *,
    seed: int = 0,
    repeats: int = 5,
    warmup: int = 0,
    machine_label: str | None = None,
) -> dict[str, Any]:
    replay_path = Path(data_dir) / "feedback_replay.jsonl"
    if not replay_path.is_file():
        raise SystemExit(f"feedback replay not found: {replay_path}")
    if repeats < 1 or warmup < 0:
        raise SystemExit("--repeats must be >= 1 and --warmup >= 0")
    events = load_replay_events(replay_path)
    stream = build_stream(events)
    if warmup >= len(stream):
        raise SystemExit(f"--warmup must be below the {len(stream)} decisions of the stream")
    configs = _load_configs(Path(config_dir))
    published = _load_published()

    methods: dict[str, Any] = {}
    for method in rac.METHODS:
        counts: dict[str, Any] | None = None
        select_all: list[int] = []
        update_all: list[int] = []
        combined_all: list[int] = []
        combined_p95: list[float] = []
        for _ in range(repeats):
            result, select_ns, update_ns = time_method(method, stream, configs[method], seed=seed)
            repeat_counts = counts_from_result(result)
            if counts is not None and repeat_counts != counts:
                raise SystemExit(f"{method}: counts differ between repeats (replay is not deterministic)")
            counts = repeat_counts
            select_ns, update_ns = select_ns[warmup:], update_ns[warmup:]
            combined = [a + b for a, b in zip(select_ns, update_ns)]
            select_all += select_ns
            update_all += update_ns
            combined_all += combined
            combined_p95.append(summarize_us(combined)["p95_us"])
        assert counts is not None
        entry: dict[str, Any] = {
            "counts": counts,
            "latency_us": {
                "select": summarize_us(select_all),
                "update": summarize_us(update_all),
                "combined": summarize_us(combined_all),
            },
            "combined_p95_us_per_repeat": combined_p95,
            "combined_p95_us_median_of_repeats": round(statistics.median(combined_p95), 3),
        }
        if published is not None and method in published:
            equal = compare_counts(counts, published[method])
            entry["counts_equal_to_published"] = equal
            entry["all_counts_equal_to_published"] = all(equal.values())
        methods[method] = entry

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "hot_path_timing",
        "comparable_to_paper": False,
        "notice": NOTICE,
        "environment": collect_environment(machine_label),
        "stream": {
            "description": (
                f"reconstruction of the live-200 stream: {PASSES} consecutive passes over the "
                f"{len(events)} replay events, one policy per method, online updates across passes"
            ),
            "dataset": Path(data_dir).name,
            "events_per_pass": len(events),
            "passes": PASSES,
            "decisions_per_method": len(stream),
            "seed": seed,
        },
        "timing": {
            "timer": "time.perf_counter_ns",
            "timed_calls": ["policy.select_action", "policy.update"],
            "repeats": repeats,
            "warmup_decisions_excluded_per_repeat": warmup,
        },
        "methods": methods,
    }


def check_output_dir(output_dir: Path) -> None:
    """Refuse the manifest's results directory: nothing written here may be mistaken for a paper result."""
    if Path(output_dir).resolve() == MANIFEST_OUTPUT_DIR.resolve():
        raise SystemExit("refusing to write into the paper results directory (reports/paper)")


def output_path(output_dir: Path, report: Mapping[str, Any]) -> Path:
    """``<output_dir>/hot_path_timing_<UTC date>_<label>.json``."""
    environment = report["environment"]
    label = re.sub(r"[^A-Za-z0-9_.-]+", "-", environment["machine_label"] or "unlabelled").strip("-")
    return Path(output_dir) / f"hot_path_timing_{environment['date_utc']}_{label or 'unlabelled'}.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--data-dir", default=str(ROOT / "data" / "paper_seed"))
    parser.add_argument("--config-dir", default=str(ROOT / "configs" / "rl"))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--repeats", type=int, default=5, help="whole-stream repeats (default 5)")
    parser.add_argument("--warmup", type=int, default=0, help="decisions excluded at the start of each repeat")
    parser.add_argument("--machine-label", default=None, help="free-text label stored in the report")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    check_output_dir(Path(args.output_dir))
    report = run_timing(
        Path(args.data_dir),
        Path(args.config_dir),
        seed=args.seed,
        repeats=args.repeats,
        warmup=args.warmup,
        machine_label=args.machine_label,
    )
    path = output_path(Path(args.output_dir), report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(report["notice"])
    environment = report["environment"]
    print(f"date {environment['date_utc']}  label {environment['machine_label']}  {environment['cpu_model']}")
    print(f"{'method':32s} {'median p95 select+update (us)':>30s}  counts==published")
    for method, entry in report["methods"].items():
        equal = entry.get("all_counts_equal_to_published", "n/a")
        print(f"{method:32s} {entry['combined_p95_us_median_of_repeats']:>30.3f}  {equal}")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
