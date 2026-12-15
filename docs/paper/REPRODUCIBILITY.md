# Learning When to Remember: Reproducibility

This document gives reproducibility commands for **Learning When to Remember: Risk-Sensitive Contextual Bandits for Abstention-Aware Memory Retrieval in LLM-Based Coding Agents**.

## Fixed environment assumptions

- This repository is `codex-issue-memory`. The seed data and its builder carry an older repository name as a data value; it is kept so that the seed files regenerate byte for byte.
- Python import/package root: `codex_issue_memory` under `src/codex_issue_memory`.
- Do not rename the package.
- Paper seed/full benchmark generation uses no network, hosted LLM, or external API calls.
- Run every command from the repository root: the default config and data paths (`configs/rl`, `configs/paper/default.json`, `data/paper_seed`) are relative to the working directory, and a step run from another directory stops with an error that names the missing path.
- Use the interpreter of the environment where the package is installed. The `Makefile` picks `venv/bin/python` when it exists and `python3` otherwise; pass another one with `make PYTHON=...`, for example `make paper-all-smoke PYTHON=/path/to/env/bin/python`.
- The byte-for-byte reproduction of the 42 smoke result files was checked on Python 3.10 and 3.12 in CI. Python 3.11 is supported by the package but was not run for this check.

## Seeds and scales

- Default seed: `0`.
- Multi-seed RL smoke examples: `0,1`. Only `epsilon_greedy` and `thompson` use the seed; the other eight compared methods give identical results for every seed, so their seed-level confidence interval has zero width. The sample is the 40 replay events of `data/paper_seed`, not 40 per seed. See [EVIDENCE.md](EVIDENCE.md#3-seeds).
- Full paper multi-seed target: `0,1,2,3,4,5,6,7,8,9`.
- Smoke scale: `data/paper_seed`.
- Full scale: `data/paper_benchmark`.

## Dataset regeneration

```bash
python experiments/build_paper_benchmark.py --scale smoke --seed 0 --output-dir data/paper_seed
python experiments/build_paper_benchmark.py --scale full --seed 0 --output-dir data/paper_benchmark
```

Expected manifests:

- smoke: 24 queries, 96 paraphrases, 32 hard negatives, 40 replay events.
- full: 400 queries, 1600 paraphrases, 1000 hard negatives, 3000 replay events.

## Experiment pipeline

The preferred command interface is the repository `Makefile`. Each target writes
paper artifacts under `reports/paper` and fails loudly on command errors. A missing config file or config directory is an error that names the path (`tests/test_paper_config_resolution.py`); it no longer falls back to built-in defaults:

```bash
make paper-build-smoke
make paper-build-full
make paper-validate-data
make paper-retrieval
make paper-paraphrase
make paper-hard-negative
make paper-abstention
make paper-algorithm-comparison
make paper-bandit
make paper-reward-sensitivity
make paper-ablation
make paper-context-budget
make paper-agent-dry-run
make paper-report
make paper-plots
make paper-all-smoke
make paper-all-full
```

`paper-all-smoke` runs the smoke pipeline in this order: build, validate,
retrieval, paraphrase, hard-negative, abstention, algorithm comparison, bandit
replay, reward sensitivity, ablation, context budget, agent dry-run, report, and
plots.

`paper-all-full` runs the same sequence on `data/paper_benchmark` with
`FULL_SEEDS=0,1,2,3,4,5,6,7,8,9` by default. Override variables when needed:

```bash
make paper-all-full PYTHON=venv/bin/python OUTPUT_DIR=reports/paper FULL_SEEDS=0,1,2,3,4,5,6,7,8,9
```

For installed editable environments, the same bounded surface is available as
`issue-memory-paper`; the Make targets above simply orchestrate those commands
without mixing paper-only workflows into `issue-memory-maint`:

```bash
issue-memory-paper build-smoke --seed 0 --output-dir data/paper_seed
issue-memory-paper build-full --seed 0 --output-dir data/paper_benchmark
issue-memory-paper validate-data --data-dir data/paper_seed --data-scale smoke
issue-memory-paper retrieval --data-dir data/paper_seed --output-dir reports/paper --seed 0
issue-memory-paper paraphrase --data-dir data/paper_seed --output-dir reports/paper --seed 0
issue-memory-paper hard-negative --data-dir data/paper_seed --output-dir reports/paper --seed 0
issue-memory-paper abstention --data-dir data/paper_seed --output-dir reports/paper --seed 0
issue-memory-paper algorithm-comparison --data-dir data/paper_seed --output-dir reports/paper --seeds 0,1
issue-memory-paper bandit --data-dir data/paper_seed --output-dir reports/paper --seeds 0,1
issue-memory-paper reward-sensitivity --data-dir data/paper_seed --output-dir reports/paper --seeds 0,1
issue-memory-paper ablation --data-dir data/paper_seed --output-dir reports/paper --seeds 0,1
issue-memory-paper context-budget --data-dir data/paper_seed --output-dir reports/paper --seed 0
issue-memory-paper agent-dry-run --data-dir data/paper_seed --output-dir reports/paper --seed 0 --max-steps 8
issue-memory-paper report --output-dir reports/paper
issue-memory-paper plots --output-dir reports/paper
```

The explicit script commands below are equivalent building blocks:

```bash
python experiments/run_retrieval_eval.py --data-dir data/paper_seed --output-dir reports/paper --seed 0
python experiments/run_paraphrase_eval.py --data-dir data/paper_seed --output-dir reports/paper --seed 0
python experiments/run_hard_negative_eval.py --data-dir data/paper_seed --output-dir reports/paper --seed 0
python experiments/run_abstention_eval.py --data-dir data/paper_seed --output-dir reports/paper --seed 0
python experiments/run_algorithm_comparison.py --data-dir data/paper_seed --output-dir reports/paper --seeds 0,1
python experiments/run_bandit_replay.py --data-dir data/paper_seed --output-dir reports/paper --seeds 0,1
python experiments/run_reward_sensitivity.py --data-dir data/paper_seed --output-dir reports/paper --seeds 0,1
python experiments/run_ablation.py --data-dir data/paper_seed --output-dir reports/paper --seeds 0,1
python experiments/run_context_budget_eval.py --data-dir data/paper_seed --output-dir reports/paper --seed 0
python experiments/generate_paper_report.py --output-dir reports/paper
python experiments/plot_paper_results.py --output-dir reports/paper
```

Agent dry-run proxy evaluation is deterministic and does not call a live LLM.

## Expected outputs

Core outputs appear under `reports/paper/`:

- `retrieval_results.*`
- `paraphrase_results.*`
- `hard_negative_results.*`
- `abstention_results.*`
- `algorithm_comparison_results.*`
- `bandit_replay_results.*`
- `bandit_learning_curve.csv`
- `reward_sensitivity.*`
- `ablation_results.*`
- `context_budget_results.*`
- `PAPER_RESULTS_SUMMARY.md`
- PNG figures under `reports/paper/figures/` when Matplotlib is available.

## Compare with the published files

The 42 result files of the arXiv v1 release are in `data/paper_published/reports_paper`,
byte for byte. `tests/fixtures/paper_smoke_sha256.json` lists their sha256 values, and
`tests/test_paper_published_files.py` checks that the committed files match the list.
To compare them with a fresh run from the repository root:

```bash
make paper-all-smoke OUTPUT_DIR=/tmp/paper_out
for f in data/paper_published/reports_paper/*; do cmp "$f" "/tmp/paper_out/$(basename "$f")" || echo "differs: $f"; done
```

No `differs:` line means all 42 regenerated files equal the published ones. The plot
report and figures are not among the 42 (they need `matplotlib`).

## Config directories

A config file that is present must also be a config. A method config in `configs/rl/`
is a JSON object whose `method_name` equals its file name and which holds a
`policy_parameters` and a `reward_parameters` object; a paper config needs a
`method_name` and a `thresholds` object. Anything else, and a second file for one
method, stops the step with an error that names the file; nothing is written.

- Paper retrieval/static configs: `configs/paper/`.
- RL/reward configs: `configs/rl/`.
- Default reward constants: `alpha=2.0`, `beta=1.0`, `kappa=0.5`, `gamma=4.0`, `delta=1.0`, `eta=0.001`, `lambda_token=0.01`.
- Controlled reward deviations: `risk_sensitive_thompson` uses `gamma=6.0`; `reward_fp_sensitive` config uses `gamma=8.0`. `risk_sensitive_thompson` and `full_rscb_mc` are one policy class and also differ in 11 policy values ([EVIDENCE.md](EVIDENCE.md#2-compared-methods)).

## Limitations

- Offline replay is not a live counterfactual guarantee.
- Context-budget and agent dry-run outputs are proxy evaluations.
- No LLM calls occur in the paper seed/full benchmark pipeline.
- No network access is required for deterministic regeneration.
- What the published numbers do and do not show (seed invariance, the trusted-injection bypass, false-positive denominators, the live-200 table) is in [EVIDENCE.md](EVIDENCE.md).
- Claims should cite generated artifacts and should be downgraded when artifacts show negative or inconclusive results.
