# Paper Results Summary

## Paper title

Learning When to Remember: Risk-Sensitive Contextual Bandits for Abstention-Aware Memory Retrieval in LLM-Based Coding Agents

- No required inputs are missing.

## Dataset summary

- Canonical retrieval queries: `24`.
- Paraphrase set: `24` originals and `96` paraphrase variants.
- Hard-negative safety cases: `32`.
- Abstention evaluation cases: `56`.
- Offline replay episodes per seed: `40`.
- Context-budget proxy cases: `24`.
- Optional agent dry-run task catalog size: `5`.

## Benchmark scale

- Current loaded report artifacts appear to be **smoke-scale / CI evidence**; run `make paper-all-full PYTHON=.venv/bin/python` to regenerate full benchmark evidence.
- Retrieval methods evaluated: `5`.
- Algorithm-comparison methods: `10` across seeds `0, 1`.
- Bandit replay policies: `7` with rolling window `10`.
- Reward-sensitivity sweep size: `108` configurations.
- Ablation variants reported: `14`.

## Main retrieval performance

- Best Recall@1: `lexical_only` at `1.000` with MRR `1.000` over `24` queries.
- Best MRR: `lexical_only` at `1.000`; Top-1 accuracy `1.000` and mean latency `1.640` ms.

## Paraphrase robustness

- Highest paraphrase Recall@1: `oracle_upper_bound` at `1.000`.
- Smallest paraphrase drop: `oracle_upper_bound` at `0.000%` from the original Recall@1 baseline.
- Lowest misleading paraphrase false-positive rate: `lexical_only` at `0.0%`.

## Hard-negative safety

- Lowest hard-negative false-positive rate: `static_hybrid_with_abstention` at `0.0%` with unsafe injection rate `0.0%`.
- Strongest correct-abstention behavior: `static_hybrid_with_abstention` at `100.0%`; ambiguous-safe rate `0.0%`.

## Abstention behavior

- Lowest abstention risk: `static_hybrid_with_abstention` at `0.0%` with coverage `0.0%`.
- Highest coverage: `static_hybrid` at `100.0%` with wrong-abstention rate `0.0%`.
- Risk-coverage curve points available: `206`.

## Main algorithm comparison

- Best cumulative reward overall: `oracle_upper_bound` at `-5.900 [-5.900, -5.900]`.
- Best non-oracle method: `full_rscb_mc` at `-31.740 [-31.740, -31.740]` with false-positive rate `0.000 [0.000, 0.000]`.
- Best non-oracle success rate: `full_rscb_mc` at `0.625 [0.625, 0.625]`.
- Full RSCB-MC succeeded on `50` of `80` replay cases across all reported seeds (success rate `62.5%`).
- Success means accepted/verified reuse or safe abstention. Safe abstention includes explicit abstain cases and abstaining instead of injecting on replay-labeled false-positive cases.
- False-positive acceptance criterion: passed.

## RL feedback adaptation

- Best replay cumulative reward: `oracle_upper_bound` at `-5.900 [-5.900, -5.900]`.
- Strongest false-positive adaptation (more negative is better): `risk_sensitive_thompson` at `0.000 [0.000, 0.000]`.
- Learning-curve rows cover `40` replay episodes per seed.

## Reward sensitivity

- Best configuration: `fp1_acc0p5_cab0p5_tok0` for `risk_sensitive_thompson` with risk-adjusted utility `-14.982`.
- Lowest false-positive configuration: `fp1_acc0p5_cab0p5_tok0` at false-positive rate `0.0%`.
- False-positive penalty sweep points: -1.0, -2.5, -4.0, -8.0.

## Ablation study

- Best ablation utility: `oracle_upper_bound` at `-9.148`.
- Full RSCB-MC baseline utility: `-15.793` with regret proxy `25.840`.
- Explicit not-applicable variants: minus_preference_rules, minus_safe_override.

## Context-budget trade-off

- Best risk-adjusted utility: `no_memory` at `0.608`.
- Cheapest memory mode: `no_memory` at `0.000` estimated tokens and `0.000` ms latency.
- Highest expected success proxy: `short_hint` at `0.745`.

## Agent dry-run result if available

- Highest task-success runner: `policy_memory` at `100.0%` with utility `0.911`.
- Fewest false-memory injections: `without_memory` at `0`.

## Statistical confidence intervals

- Algorithm comparison CI rows: `230` (95% bootstrap CI when present).
- Bandit replay summary rows with inline mean[CI] formatting: `7`.
- Reward-sensitivity metric-CI summaries: `8`.
- Ablation CI rows: `154`.
- Retrieval, paraphrase, hard-negative, abstention, and context-budget sections remain point-estimate summaries unless separate CI artifacts are added.

## Limitations

- No required artifact files were missing at summary time.
- Logged-feedback replay is an offline proxy, not a true counterfactual guarantee; policy rewards reuse observed feedback labels unless the log contains action-conditional outcomes.
- Current policy updates consume categorical reward signs/components; therefore reward magnitude changes alter reported utility directly, but may not alter action selection unless they change component signs.

## Reproducibility commands

```bash
python experiments/run_retrieval_eval.py --output-dir reports/paper
python experiments/run_paraphrase_eval.py --output-dir reports/paper
python experiments/run_hard_negative_eval.py --output-dir reports/paper
python experiments/run_abstention_eval.py --output-dir reports/paper
python experiments/run_algorithm_comparison.py --output-dir reports/paper
python experiments/run_bandit_replay.py --output-dir reports/paper
python experiments/run_reward_sensitivity.py --output-dir reports/paper
python experiments/run_ablation.py --output-dir reports/paper
python experiments/run_context_budget_eval.py --output-dir reports/paper
python - <<'PY'
from agent_eval.runners import evaluate_all_runners, write_agent_eval_outputs
rows = evaluate_all_runners(data_dir='data/paper_seed', max_steps=8, seed=0)
write_agent_eval_outputs(rows, 'reports/paper/agent_eval_results.json')
PY
python experiments/generate_paper_report.py --output-dir reports/paper
python experiments/plot_paper_results.py --output-dir reports/paper
```
