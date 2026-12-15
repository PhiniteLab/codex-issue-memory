from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Callable, Protocol, cast


ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
EXPERIMENTS = ROOT / "experiments"
AGENT_EVAL = ROOT / "agent_eval"

DEFAULT_SMOKE_DATA_DIR = "data/paper_seed"
DEFAULT_FULL_DATA_DIR = "data/paper_benchmark"
DEFAULT_OUTPUT_DIR = "reports/paper"
DEFAULT_PAPER_CONFIG = "configs/paper/default.json"
DEFAULT_RL_CONFIG_DIR = "configs/rl"
DEFAULT_SEED = 0
DEFAULT_SMOKE_SEEDS = "0,1"
DEFAULT_FULL_SEEDS = "0,1,2,3,4,5,6,7,8,9"
DEFAULT_AGENT_MAX_STEPS = 8

CommandFn = Callable[[argparse.Namespace], int]


class ArgvMain(Protocol):
    def __call__(self, argv: Sequence[str] | None = None) -> int | None: ...


def _ensure_repo_context() -> None:
    missing = [path.name for path in (EXPERIMENTS, AGENT_EVAL) if not path.exists()]
    if missing:
        joined = ", ".join(sorted(missing))
        raise SystemExit(
            "issue-memory-paper requires a source checkout containing "
            f"{joined} alongside src/codex_issue_memory."
        )
    for candidate in (ROOT, SRC, EXPERIMENTS):
        rendered = str(candidate)
        if rendered not in sys.path:
            sys.path.insert(0, rendered)


def _run_module(module_name: str, argv: Sequence[str]) -> int:
    _ensure_repo_context()
    module = importlib.import_module(module_name)
    module_main = getattr(module, "main", None)
    if not callable(module_main):
        raise SystemExit(f"{module_name} does not expose a callable main(argv)")
    main = cast(ArgvMain, module_main)
    result = main(list(argv))
    return 0 if result is None else int(result)


def _write_json(payload: dict[str, object]) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))


def _cmd_build_smoke(args: argparse.Namespace) -> int:
    _ensure_repo_context()
    from experiments.build_paper_benchmark import build_dataset, write_dataset

    rows = build_dataset("smoke", int(args.seed))
    manifest = write_dataset(
        Path(args.output_dir),
        rows,
        scale="smoke",
        seed=int(args.seed),
    )
    _write_json(
        {
            "counts": manifest["counts"],
            "output_dir": args.output_dir,
            "scale": "smoke",
            "seed": int(args.seed),
        }
    )
    return 0


def _cmd_build_full(args: argparse.Namespace) -> int:
    _ensure_repo_context()
    from experiments.build_paper_benchmark import build_dataset, write_dataset

    rows = build_dataset("full", int(args.seed))
    manifest = write_dataset(
        Path(args.output_dir),
        rows,
        scale="full",
        seed=int(args.seed),
    )
    _write_json(
        {
            "counts": manifest["counts"],
            "output_dir": args.output_dir,
            "scale": "full",
            "seed": int(args.seed),
        }
    )
    return 0


def _cmd_validate_data(args: argparse.Namespace) -> int:
    _ensure_repo_context()
    from experiments.build_paper_benchmark import validate_benchmark_dir

    validation = validate_benchmark_dir(Path(args.data_dir), scale=args.data_scale)
    _write_json(
        {
            "command": "validate-data",
            "data_dir": args.data_dir,
            "data_scale": args.data_scale,
            "validation": validation,
        }
    )
    return 0


def _cmd_retrieval(args: argparse.Namespace) -> int:
    return _run_module(
        "experiments.run_retrieval_eval",
        [
            "--data-dir",
            args.data_dir,
            "--config",
            args.config,
            "--output-dir",
            args.output_dir,
            "--seed",
            str(args.seed),
        ],
    )


def _cmd_paraphrase(args: argparse.Namespace) -> int:
    return _run_module(
        "experiments.run_paraphrase_eval",
        [
            "--data-dir",
            args.data_dir,
            "--config",
            args.config,
            "--output-dir",
            args.output_dir,
            "--seed",
            str(args.seed),
        ],
    )


def _cmd_hard_negative(args: argparse.Namespace) -> int:
    return _run_module(
        "experiments.run_hard_negative_eval",
        [
            "--data-dir",
            args.data_dir,
            "--config",
            args.config,
            "--output-dir",
            args.output_dir,
            "--seed",
            str(args.seed),
        ],
    )


def _cmd_abstention(args: argparse.Namespace) -> int:
    return _run_module(
        "experiments.run_abstention_eval",
        [
            "--data-dir",
            args.data_dir,
            "--config",
            args.config,
            "--output-dir",
            args.output_dir,
            "--seed",
            str(args.seed),
        ],
    )


def _cmd_algorithm_comparison(args: argparse.Namespace) -> int:
    return _run_module(
        "experiments.run_algorithm_comparison",
        [
            "--data-dir",
            args.data_dir,
            "--config-dir",
            args.config_dir,
            "--output-dir",
            args.output_dir,
            "--seeds",
            args.seeds,
        ],
    )


def _cmd_bandit(args: argparse.Namespace) -> int:
    argv = [
        "--data-dir",
        args.data_dir,
        "--config-dir",
        args.config_dir,
        "--output-dir",
        args.output_dir,
        "--seeds",
        args.seeds,
    ]
    if args.reward_config:
        argv.extend(["--reward-config", args.reward_config])
    return _run_module("experiments.run_bandit_replay", argv)


def _cmd_reward_sensitivity(args: argparse.Namespace) -> int:
    return _run_module(
        "experiments.run_reward_sensitivity",
        [
            "--data-dir",
            args.data_dir,
            "--config-dir",
            args.config_dir,
            "--output-dir",
            args.output_dir,
            "--seeds",
            args.seeds,
        ],
    )


def _cmd_ablation(args: argparse.Namespace) -> int:
    return _run_module(
        "experiments.run_ablation",
        [
            "--data-dir",
            args.data_dir,
            "--config-dir",
            args.config_dir,
            "--output-dir",
            args.output_dir,
            "--seeds",
            args.seeds,
        ],
    )


def _cmd_context_budget(args: argparse.Namespace) -> int:
    return _run_module(
        "experiments.run_context_budget_eval",
        [
            "--data-dir",
            args.data_dir,
            "--output-dir",
            args.output_dir,
            "--seed",
            str(args.seed),
            "--mu",
            str(args.mu),
            "--lambda",
            str(args.lambda_weight),
            "--eta",
            str(args.eta),
        ],
    )


def _cmd_agent_dry_run(args: argparse.Namespace) -> int:
    _ensure_repo_context()
    from agent_eval.runners import evaluate_all_runners, write_agent_eval_outputs

    output_path = Path(args.output_dir) / "agent_eval_results.json"
    rows = evaluate_all_runners(
        data_dir=args.data_dir,
        max_steps=int(args.max_steps),
        seed=int(args.seed),
        mu=float(args.mu),
        lambda_weight=float(args.lambda_weight),
        eta=float(args.eta),
    )
    write_agent_eval_outputs(rows, output_path)
    _write_json(
        {
            "command": "agent-dry-run",
            "data_dir": args.data_dir,
            "max_steps": int(args.max_steps),
            "output": str(output_path),
            "runner_count": len(rows),
            "seed": int(args.seed),
        }
    )
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    argv = ["--results-dir", args.results_dir]
    if args.output_dir:
        argv.extend(["--output-dir", args.output_dir])
    if args.output:
        argv.extend(["--output", args.output])
    if args.run_missing:
        argv.append("--run-missing")
    return _run_module("experiments.generate_paper_report", argv)


def _cmd_plots(args: argparse.Namespace) -> int:
    argv = ["--results-dir", args.results_dir]
    if args.output_dir:
        argv.extend(["--output-dir", args.output_dir])
    if args.figures_dir:
        argv.extend(["--figures-dir", args.figures_dir])
    if args.report:
        argv.extend(["--report", args.report])
    return _run_module("experiments.plot_paper_results", argv)


def _dataset_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
    *,
    name: str,
    help_text: str,
    default_data_dir: str,
    func: CommandFn,
) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(name, help=help_text)
    parser.add_argument("--data-dir", default=default_data_dir)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.set_defaults(func=func)
    return parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run offline paper experiment commands for codex-issue-memory without "
            "changing the codex_issue_memory import root."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    build_smoke = subparsers.add_parser("build-smoke", help="Generate the deterministic smoke paper dataset.")
    build_smoke.add_argument("--seed", type=int, default=DEFAULT_SEED)
    build_smoke.add_argument("--output-dir", default=DEFAULT_SMOKE_DATA_DIR)
    build_smoke.set_defaults(func=_cmd_build_smoke)

    build_full = subparsers.add_parser("build-full", help="Generate the deterministic full paper benchmark.")
    build_full.add_argument("--seed", type=int, default=DEFAULT_SEED)
    build_full.add_argument("--output-dir", default=DEFAULT_FULL_DATA_DIR)
    build_full.set_defaults(func=_cmd_build_full)

    validate = subparsers.add_parser("validate-data", help="Validate a generated paper dataset directory.")
    validate.add_argument("--data-dir", default=DEFAULT_SMOKE_DATA_DIR)
    validate.add_argument("--data-scale", choices=("smoke", "full"), default="smoke")
    validate.set_defaults(func=_cmd_validate_data)

    retrieval = _dataset_parser(
        subparsers,
        name="retrieval",
        help_text="Run the retrieval benchmark over a paper dataset.",
        default_data_dir=DEFAULT_SMOKE_DATA_DIR,
        func=_cmd_retrieval,
    )
    retrieval.add_argument("--config", default=DEFAULT_PAPER_CONFIG)

    paraphrase = _dataset_parser(
        subparsers,
        name="paraphrase",
        help_text="Run the paraphrase robustness benchmark.",
        default_data_dir=DEFAULT_SMOKE_DATA_DIR,
        func=_cmd_paraphrase,
    )
    paraphrase.add_argument("--config", default=DEFAULT_PAPER_CONFIG)

    hard_negative = _dataset_parser(
        subparsers,
        name="hard-negative",
        help_text="Run the hard-negative abstention safety benchmark.",
        default_data_dir=DEFAULT_SMOKE_DATA_DIR,
        func=_cmd_hard_negative,
    )
    hard_negative.add_argument("--config", default=DEFAULT_PAPER_CONFIG)

    abstention = _dataset_parser(
        subparsers,
        name="abstention",
        help_text="Run risk/coverage abstention evaluation.",
        default_data_dir=DEFAULT_SMOKE_DATA_DIR,
        func=_cmd_abstention,
    )
    abstention.add_argument("--config", default=DEFAULT_PAPER_CONFIG)

    algorithm = subparsers.add_parser("algorithm-comparison", help="Run the offline RL algorithm comparison.")
    algorithm.add_argument("--data-dir", default=DEFAULT_SMOKE_DATA_DIR)
    algorithm.add_argument("--config-dir", default=DEFAULT_RL_CONFIG_DIR)
    algorithm.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    algorithm.add_argument("--seeds", default=DEFAULT_SMOKE_SEEDS)
    algorithm.set_defaults(func=_cmd_algorithm_comparison)

    bandit = subparsers.add_parser("bandit", help="Run the bandit replay and learning-curve benchmark.")
    bandit.add_argument("--data-dir", default=DEFAULT_SMOKE_DATA_DIR)
    bandit.add_argument("--config-dir", default=DEFAULT_RL_CONFIG_DIR)
    bandit.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    bandit.add_argument("--seeds", default=DEFAULT_SMOKE_SEEDS)
    bandit.add_argument("--reward-config", default="")
    bandit.set_defaults(func=_cmd_bandit)

    reward = subparsers.add_parser("reward-sensitivity", help="Run the reward sensitivity sweep.")
    reward.add_argument("--data-dir", default=DEFAULT_SMOKE_DATA_DIR)
    reward.add_argument("--config-dir", default=DEFAULT_RL_CONFIG_DIR)
    reward.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    reward.add_argument("--seeds", default=DEFAULT_SMOKE_SEEDS)
    reward.set_defaults(func=_cmd_reward_sensitivity)

    ablation = subparsers.add_parser("ablation", help="Run the deterministic ablation study.")
    ablation.add_argument("--data-dir", default=DEFAULT_SMOKE_DATA_DIR)
    ablation.add_argument("--config-dir", default=DEFAULT_RL_CONFIG_DIR)
    ablation.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    ablation.add_argument("--seeds", default=DEFAULT_SMOKE_SEEDS)
    ablation.set_defaults(func=_cmd_ablation)

    context_budget = subparsers.add_parser("context-budget", help="Run the offline context-budget proxy evaluation.")
    context_budget.add_argument("--data-dir", default=DEFAULT_SMOKE_DATA_DIR)
    context_budget.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    context_budget.add_argument("--seed", type=int, default=DEFAULT_SEED)
    context_budget.add_argument("--mu", type=float, default=2.0)
    context_budget.add_argument("--lambda", dest="lambda_weight", type=float, default=0.1)
    context_budget.add_argument("--eta", type=float, default=0.05)
    context_budget.set_defaults(func=_cmd_context_budget)

    agent_dry_run = subparsers.add_parser("agent-dry-run", help="Run the deterministic offline agent dry-run proxy suite.")
    agent_dry_run.add_argument("--data-dir", default=DEFAULT_SMOKE_DATA_DIR)
    agent_dry_run.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    agent_dry_run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    agent_dry_run.add_argument("--max-steps", type=int, default=DEFAULT_AGENT_MAX_STEPS)
    agent_dry_run.add_argument("--mu", type=float, default=2.0)
    agent_dry_run.add_argument("--lambda", dest="lambda_weight", type=float, default=0.1)
    agent_dry_run.add_argument("--eta", type=float, default=0.05)
    agent_dry_run.set_defaults(func=_cmd_agent_dry_run)

    report = subparsers.add_parser("report", help="Generate the paper Markdown summary from experiment artifacts.")
    report.add_argument("--results-dir", default=DEFAULT_OUTPUT_DIR)
    report.add_argument("--output-dir", default="")
    report.add_argument("--output", default="")
    report.add_argument("--run-missing", action="store_true")
    report.set_defaults(func=_cmd_report)

    plots = subparsers.add_parser("plots", help="Generate paper plots and the stage plot report.")
    plots.add_argument("--results-dir", default=DEFAULT_OUTPUT_DIR)
    plots.add_argument("--output-dir", default="")
    plots.add_argument("--figures-dir", default="")
    plots.add_argument("--report", default="")
    plots.set_defaults(func=_cmd_plots)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func_obj = getattr(args, "func", None)
    if not callable(func_obj):
        parser.error("missing paper command handler")
    func = cast(CommandFn, func_obj)
    return func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
