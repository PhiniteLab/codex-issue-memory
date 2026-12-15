# What the published evidence shows

This page states what the results of the paper *Learning When to Remember*
(arXiv:2604.27283) do and do not show, as far as this repository can check them.
Where the revised version of the paper differs from the first arXiv version on a
point below, the page says which version it means.
Every statement names the file, test or command that backs it. Section 10 lists
the numbers in a table that `tests/test_evidence_claims.py` re-checks against
regenerated output, so a value on this page cannot drift from the result files
without a test failing.

Nothing here says that RSCB-MC retrieves better than the baseline decision
policy. The measurements below do not support that statement.

## 1. What the numbers are

- **Scale.** The offline results come from `data/paper_seed`: 24 queries, 96
  paraphrases, 32 hard negatives and 40 replay events (`make paper-build-smoke`; the line counts of the files in `data/paper_seed`
  and [REPRODUCIBILITY.md](REPRODUCIBILITY.md)). They are a smoke-scale run, not a study.
- **Labels are proxies.** Success, false positive and abstention are derived by
  rules in `experiments/run_algorithm_comparison.py` from the replay events. No
  user and no language model produced a label.
- **No live sessions.** Nothing here was measured inside a Codex session.
- **Reproduction.** `make paper-all-smoke` writes the result files into
  `reports/paper`. `make paper-verify-smoke` regenerates them in a temporary
  directory and compares each with `tests/fixtures/paper_smoke_sha256.json`
  (`tests/test_paper_smoke_reproduction.py`). The manifest lists 42 result files.
  Those 42 files are in this repository, in `data/paper_published/reports_paper`:
  the result files of the arXiv v1 release, copied byte for byte.
  `tests/test_paper_published_files.py` checks that each has the sha256 of the
  manifest, so a reader does not have to trust the checksum list alone: run
  `make paper-all-smoke` and compare each regenerated file with the published one
  ([REPRODUCIBILITY.md](REPRODUCIBILITY.md#compare-with-the-published-files)). The
  pipeline reproduces them byte for byte from the repository root. The manifest
  itself has one commit in its history, the one that added it.
- **Missing or malformed configs now fail.** Before the change that added
  `tests/test_paper_config_resolution.py`, a config directory that was not found
  relative to the working directory fell back silently to built-in defaults. Run
  from another directory, 18 of the 42 files differed and the exit code was 0
  (measured once on the tree before this change, by running the steps from an empty
  directory; the count can be regenerated from that tree and no test pins it).
  Now the same call exits with an error that names the missing path. The same
  holds for an explicit config directory that exists but has no file for a method
  that the step runs, in the algorithm-comparison, bandit, ablation and
  reward-sensitivity steps: the error names the method and the directory
  (`test_partial_config_dir_fails_for_bandit_ablation_and_reward_sensitivity`).
  A file that is present but is not a config fails as well: a method config must be
  a JSON object whose `method_name` is its file name and which holds a
  `policy_parameters` and a `reward_parameters` object (a second file for the same
  method is refused), and a paper config needs a `method_name` and a `thresholds`
  object (`tests/test_paper_config_resolution.py`). Unknown keys and a misspelt
  flag inside a valid config are not detected: a mistyped
  `rl_safety_bypass_enabled` leaves the bypass on.
  The default config paths (`configs/rl`, `configs/paper/default.json`) are
  relative to the working directory, so the steps are run from the repository
  root; from there the outputs did not change.
- **The report reads only the files the pipeline writes.** A leftover
  `reward_sensitivity_results.json` in the output directory, a name no step
  writes, no longer replaces `reward_sensitivity.json` in the summary
  (`tests/test_paper_report_inputs.py`).

## 2. Compared methods

The comparison table has ten rows (`METHODS` in
`experiments/run_algorithm_comparison.py`).

| Row | What builds it | Policy config | Uses the seed |
| --- | --- | --- | --- |
| `lexical_only` | `LexicalOnlyPolicy` | none | no |
| `static_hybrid` | `StaticHybridPolicy` | none | no |
| `static_hybrid_with_abstention` | `StaticAbstentionPolicy` | `configs/rl/reward_default.json` | no |
| `epsilon_greedy` | `EpsilonGreedyPolicy` | `configs/rl/epsilon_greedy.json` | yes |
| `ucb1` | `UCB1Policy` | `configs/rl/ucb1.json` | no |
| `thompson` | `ThompsonPolicy` | `configs/rl/thompson.json` | yes |
| `linucb` | `LinUCBPolicy` | `configs/rl/linucb.json` | no |
| `risk_sensitive_thompson` | `RiskSensitiveThompsonPolicy` | `configs/rl/risk_sensitive_thompson.json` | no |
| `full_rscb_mc` | `RiskSensitiveThompsonPolicy` | `configs/rl/full_rscb_mc.json` | no |
| `oracle_upper_bound` | `OracleUpperBoundReplayPolicy` | `configs/rl/reward_default.json` | no |

Backed by `tests/test_benchmark_semantics.py`:
`test_both_rscb_rows_are_one_policy_class` and
`test_only_two_of_ten_methods_depend_on_the_seed`.

**`full_rscb_mc` and `risk_sensitive_thompson` are one class with two parameter
sets.** The second row is the RSCB-MC class with an earlier parameter set. They
differ in 11 policy values and in the reward parameter `gamma`
(`test_the_two_rows_differ_in_exactly_the_pinned_values` pins the list, so a
config edit fails the test, and `test_the_policy_value_table_matches_the_configs`
compares the values below with the config files):

| Value | `full_rscb_mc` | `risk_sensitive_thompson` |
| --- | --- | --- |
| `abstention_bias` | 0.8 | 0.75 |
| `context_weight` | 0.55 | 0.45 |
| `contextual_learning_rate` | 0.05 | 0.04 |
| `contextual_model_weight` | 0.25 | 0.15 |
| `contextual_risk_model_weight` | 0.30 | 0.20 |
| `mu` | 2.5 | 2.0 |
| `risk_confidence_penalty_weight` | 0.035 | 0.04 |
| `rl_trust_margin` | 0.0 | 0.02 |
| `rl_trust_value_threshold` | 0.06 | 0.08 |
| `safety_risk_weight` | 1.35 | 1.25 |
| `theoretical_exploration_weight` | 0.04 | 0.03 |
| reward `gamma` | 4.0 | 6.0 |

These are the values of the built policies. The raw `policy_parameters` of the two
config files differ in 14 keys: these 11, `cvar_alpha` (not read, see below), the
label `algorithm` and the list `feature_names`. The last two make no difference to
the built policies: the test above finds no difference beyond the 11 values.

- **"Thompson" names a policy that never samples.** The class scores actions with
  Beta posterior means. Its random generator is built and never read:
  `test_rscb_policies_never_draw_from_their_rng` replays both rows with every
  random-number call forbidden and completes. The same guard fails for the two
  rows that do sample (`test_the_rng_guard_catches_a_policy_that_does_sample`).
- **`cvar_alpha` is not read.** `configs/rl/risk_sensitive_thompson.json` sets
  `cvar_alpha` to 0.1. No code reads it, so the row has no CVaR objective;
  `test_cvar_alpha_in_the_baseline_config_is_not_read` shows that changing it
  changes no decision.
- The row labels in the 42 published files are unchanged.

## 3. Seeds

- **Eight of ten rows ignore the seed.** The seed reaches only the policy
  constructor and the episode label; the event stream is the same file for every
  seed. Only `epsilon_greedy` and `thompson` draw random numbers. For the other
  eight, four different seeds give identical action sequences and identical metric rows
  (`test_only_two_of_ten_methods_depend_on_the_seed`,
  `test_seeds_zero_and_one_give_identical_results_for_eight_methods`). Both
  RSCB-MC rows are among the eight.
- **The confidence interval of those rows has zero width.** For these eight rows
  `algorithm_comparison_ci.csv` reports an interval over two identical runs, for
  example `25.000 [25.000, 25.000]` for `full_rscb_mc`. It is not a measure of
  uncertainty. The notes column says "mean ± 95% CI over deterministic seeds",
  and that text is unchanged.
- **The sample is 40 events.** A total of 50 successes over 80 decisions, the sum
  over seeds 0 and 1, is 25 of 40 counted twice.

## 4. The trusted-injection bypass

- `full_rscb_mc` succeeds on 25 of 40 replay events and
  `risk_sensitive_thompson` on 24. In the live-200 table the counts are 121 and
  120 of 200. Over that stream (section 8) `full_rscb_mc` also takes the
  trusted-injection path once, and with the flag off it has 120 successes and
  takes the path zero times
  (`test_live_200_lead_is_the_trusted_injection_bypass`).
- The whole difference is one decision. In the replay, `full_rscb_mc` takes the
  trusted-injection path (decision reason `rl-trusted-contextual-injection`)
  once; the other row takes it zero times. That path injects memory without going
  through the safety abstention.
- The lead is a property of the published event order. With the same 40 events in
  reverse order both rows have 25 successes and each takes the trusted-injection
  path once, so no lead remains; the page does not generalise the one-decision
  lead beyond the published order.
- With `rl_safety_bypass_enabled` set to false in a scratch copy of the config,
  `full_rscb_mc` has 24 of 40, equal to the other row and with 0 false positives
  (`test_bypass_accounts_for_the_whole_one_event_lead`). Both rows have the flag
  on; `risk_sensitive_thompson` has stricter trust settings (`rl_trust_margin`
  0.02 against 0.0, `rl_trust_value_threshold` 0.08 against 0.06) and takes the
  path zero times.
- In the first arXiv version of the paper, Algorithm 1 applied a `SafetyOverride`
  step that the text did not define, and the paper did not state that learned trust
  can skip that step. The revised version defines the predicate and the
  trusted-injection condition, states that learned contextual evidence can overrule
  the safety override through that condition, and says that the margin of
  `full_rscb_mc` over the baseline is this one decision.
- The server's shadow mode cannot reach it. A shadow controller is built fresh for
  each call and never updated, so no action has the `rl_trust_min_updates` updates
  the path needs; over the 40 replay contexts it chooses the score path 25 times
  and the safety abstention 15 times, never the trusted injection
  (`test_shadow_mode_cannot_reach_the_trusted_injection_bypass`).

## 5. False positives and their denominators

- **Replay.** Both RSCB-MC rows have 0 false positives. Only 7 of the 40 replay
  events can produce one at all; on the other 33 an injecting action is never
  labelled a false positive
  (`test_seven_of_forty_events_can_produce_a_false_positive`). `lexical_only` and `static_hybrid`, which never abstain, show 7 false
  positives each, which agrees with that count. Zero events out of 7 gives an exact one-sided 95 % upper bound of
  1 − 0.05^(1/7) = 34.8 %. The live-200 stream repeats the same 7 events five
  times, so it adds no independent evidence.
- **Hard negatives.** 0 of 32. The exact one-sided 95 % upper bound is 8.9 %.
  Both RSCB-MC rows answer `no_memory` on all 32 cases, so 0 of 32 means the
  policy never injected. The policy is built fresh from `configs/paper/default.json`
  and not updated in this evaluation. `static_hybrid_with_abstention` also has
  0 of 32; `static_hybrid`, which never abstains, has 24 of 32.

## 6. The abstention benchmark

The benchmark has 56 cases (24 queries and 32 hard negatives). Both RSCB-MC rows
answer none of them (coverage 0.0) and answer `no_memory` on every case. That is
32 correct abstentions and 24 wrong ones: 42.9 % of the cases. Every numeric column
of the row equals that of `static_hybrid_with_abstention` in
`abstention_results.csv`; the notes column differs (`policy action no_memory`
against `abstained below threshold 0.500`).

## 7. Utility

Risk-adjusted utility on the replay (higher is better): `full_rscb_mc` −15.793,
`risk_sensitive_thompson` −15.342. `full_rscb_mc` is lower. The highest value is
`static_hybrid_with_abstention` at −6.884, with 14 of 40 successes; the oracle row
is at −9.148: the oracle row is not the maximum of this metric.
(`algorithm_comparison_results.csv`, column `risk_adjusted_utility`.)

## 8. The live-200 table

- **What it is.** 40 replay events, five times each, in one stream per method:
  200 decisions per method. The 40 events are `data/paper_seed/feedback_replay.jsonl`.
- **Counts are reproduced.** Replaying five consecutive passes with seed 0, one
  policy per method with updates across passes, gives every non-timing number of
  the published table for all 10 methods: successes, false positives, abstentions,
  rewards, token cost and the per-feedback and per-action counts. They are pinned
  in `tests/fixtures/live_200_published_counts.json` and checked by
  `test_five_passes_reproduce_every_published_count`; four passes do not
  reproduce them (`test_four_passes_do_not_reproduce_the_published_counts`).
- **Latency is not reproduced.** The script that produced the published latencies
  is not in this repository. The machine and the timer are not recorded in the
  published table. The paper's p95 of 331.466 µs for `full_rscb_mc` is a reported
  value, not one this repository can reproduce.
- **A separate measurement.** `make paper-hot-path` runs
  `experiments/run_hot_path_timing.py` over the same stream and writes a dated
  report under `reports/hot_path` with the platform, Python version and an
  optional `--machine-label`. It is a new measurement, labelled as not comparable
  to the paper's number, and its files are not in the manifest. The first arXiv
  version of the paper said that the `full_rscb_mc` latency is lower than that of
  `risk_sensitive_thompson`. The revised version drops that statement, reports the
  recorded latencies as recorded values and does not attribute the difference to the
  method, because both rows run the same class on the same code path. This
  measurement has not established the ordering either.
  `tests/test_hot_path_timing.py` pins the report's shape, not any latency value.

## 9. What the server does not check

A stored fix carries `outcome: "verified"` because the caller said so. The
server runs nothing. Since this release each `issue_match` match, each
`issue_search` result, each `issue_get` episode and each `issue_record_resolution`
response carries `evidence.level` (`none`, `command_reported`, `output_reported`
or `command_and_output_reported`) and `evidence.server_checked`, which is always
false (`tests/test_evidence_label.py`). The label says what was reported, not that
it was checked. See [../USAGE.md](../USAGE.md) and the threat class in
[../THREAT_MODEL.md](../THREAT_MODEL.md).

## 10. Numbers that other documents quote

Each row is checked by `tests/test_evidence_claims.py`, which regenerates the
build-smoke, hard-negative, abstention and algorithm-comparison outputs into a
temporary directory from the repository root and compares. Source files named
without a directory are result files in that regenerated output. The locator
grammar is described in the test's docstring. A row whose locator is `test[...]`
checks that the named test exists; the test itself asserts the value when the
suite runs. A row whose locator is `calc[...]` computes its value, where a test
pins the same quantity by calling that test's own helper. Every number in the prose
of this page is the value of a row, or of the table in section 2, or is listed in
`UNPINNED` in the test with the reason no check backs it
(`test_every_number_in_the_prose_has_a_claim`).

| claim-id | value | source | locator | command |
| --- | --- | --- | --- | --- |
| replay-rscb-success | 25.000 | algorithm_comparison_results.csv | csv[method=full_rscb_mc].success_count | make paper-algorithm-comparison |
| replay-baseline-success | 24.000 | algorithm_comparison_results.csv | csv[method=risk_sensitive_thompson].success_count | make paper-algorithm-comparison |
| replay-rscb-success-rate | 0.625 | algorithm_comparison_results.csv | csv[method=full_rscb_mc].success_rate | make paper-algorithm-comparison |
| replay-baseline-success-rate | 0.600 | algorithm_comparison_results.csv | csv[method=risk_sensitive_thompson].success_rate | make paper-algorithm-comparison |
| replay-rscb-fp | 0.000 | algorithm_comparison_results.csv | csv[method=full_rscb_mc].false_positive_count | make paper-algorithm-comparison |
| replay-baseline-fp | 0.000 | algorithm_comparison_results.csv | csv[method=risk_sensitive_thompson].false_positive_count | make paper-algorithm-comparison |
| replay-lexical-fp | 7.000 | algorithm_comparison_results.csv | csv[method=lexical_only].false_positive_count | make paper-algorithm-comparison |
| replay-static-hybrid-fp | 7.000 | algorithm_comparison_results.csv | csv[method=static_hybrid].false_positive_count | make paper-algorithm-comparison |
| data-queries | 24 | data/paper_seed/queries.jsonl | lines | make paper-build-smoke |
| data-paraphrases | 96 | data/paper_seed/paraphrases.jsonl | lines | make paper-build-smoke |
| data-hard-negatives | 32 | data/paper_seed/hard_negatives.jsonl | lines | make paper-build-smoke |
| replay-events | 40 | data/paper_seed/feedback_replay.jsonl | lines | make paper-build-smoke |
| replay-fp-capable-events | 7 | tests/test_benchmark_semantics.py | calc[fp_capable_events] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| replay-fp-incapable-events | 33 | tests/test_benchmark_semantics.py | calc[fp_incapable_events] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| fp-bound-replay-pct | 34.8 | none | calc[upper95_pct(0,7)] | none |
| fp-bound-hard-negative-pct | 8.9 | none | calc[upper95_pct(0,32)] | none |
| utility-rscb | -15.793 | algorithm_comparison_results.csv | csv[method=full_rscb_mc].risk_adjusted_utility | make paper-algorithm-comparison |
| utility-baseline | -15.342 | algorithm_comparison_results.csv | csv[method=risk_sensitive_thompson].risk_adjusted_utility | make paper-algorithm-comparison |
| utility-static-abstention | -6.884 | algorithm_comparison_results.csv | csv[method=static_hybrid_with_abstention].risk_adjusted_utility | make paper-algorithm-comparison |
| utility-oracle | -9.148 | algorithm_comparison_results.csv | csv[method=oracle_upper_bound].risk_adjusted_utility | make paper-algorithm-comparison |
| success-static-abstention | 14.000 | algorithm_comparison_results.csv | csv[method=static_hybrid_with_abstention].success_count | make paper-algorithm-comparison |
| ci-rscb-success | 25.000 [25.000, 25.000] | algorithm_comparison_ci.csv | csv[method=full_rscb_mc,metric=success_count].mean_ci | make paper-algorithm-comparison |
| ci-baseline-success | 24.000 [24.000, 24.000] | algorithm_comparison_ci.csv | csv[method=risk_sensitive_thompson,metric=success_count].mean_ci | make paper-algorithm-comparison |
| ci-epsilon-success | 21.500 [21.000, 22.000] | algorithm_comparison_ci.csv | csv[method=epsilon_greedy,metric=success_count].mean_ci | make paper-algorithm-comparison |
| ci-thompson-success | 21.500 [20.000, 23.000] | algorithm_comparison_ci.csv | csv[method=thompson,metric=success_count].mean_ci | make paper-algorithm-comparison |
| ci-rscb-seeds | 2 | algorithm_comparison_ci.csv | csv[method=full_rscb_mc,metric=success_count].n | make paper-algorithm-comparison |
| seed-invariant-methods | 8 | algorithm_comparison_by_seed.csv | calc[identical_seed_rows] | make paper-algorithm-comparison |
| methods-count | 10 | tests/test_benchmark_semantics.py | calc[methods_count] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| seed-dependent-methods | 2 | tests/test_benchmark_semantics.py | calc[seed_dependent_methods] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| seed-invariant-methods-0-3 | 8 | tests/test_benchmark_semantics.py | calc[seed_invariant_methods] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| seeds-checked | 4 | tests/test_benchmark_semantics.py | calc[seeds_checked] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| seed-sum-rscb-success | 50 | algorithm_comparison_by_seed.csv | calc[seed_sum(full_rscb_mc,success_count)] | make paper-algorithm-comparison |
| seed-sum-rscb-decisions | 80 | algorithm_comparison_by_seed.csv | calc[seed_sum(full_rscb_mc,episode_count)] | make paper-algorithm-comparison |
| ci-notes-text | mean ± 95% CI over deterministic seeds | algorithm_comparison_results.csv | csv[method=full_rscb_mc].notes | make paper-algorithm-comparison |
| rng-never-drawn-test | present | tests/test_benchmark_semantics.py | test[test_rscb_policies_never_draw_from_their_rng] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| bypass-trusted-rscb | 1 | tests/test_benchmark_semantics.py | calc[bypass(trusted_on)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| bypass-trusted-baseline | 0 | tests/test_benchmark_semantics.py | calc[bypass(trusted_baseline)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| bypass-off-trusted | 0 | tests/test_benchmark_semantics.py | calc[bypass(trusted_off)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| bypass-off-success | 24 | tests/test_benchmark_semantics.py | calc[bypass(success_off)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| bypass-off-fp | 0 | tests/test_benchmark_semantics.py | calc[bypass(fp_off)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| reversed-rscb-success | 25 | tests/test_benchmark_semantics.py | calc[reversed(success_full)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| reversed-baseline-success | 25 | tests/test_benchmark_semantics.py | calc[reversed(success_baseline)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| reversed-rscb-trusted | 1 | tests/test_benchmark_semantics.py | calc[reversed(trusted_full)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| reversed-baseline-trusted | 1 | tests/test_benchmark_semantics.py | calc[reversed(trusted_baseline)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| shadow-score-path | 25 | tests/test_benchmark_semantics.py | calc[shadow(score)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| shadow-abstention | 15 | tests/test_benchmark_semantics.py | calc[shadow(abstention)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| shadow-trusted | 0 | tests/test_benchmark_semantics.py | calc[shadow(trusted)] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| cfg-rscb-mu | 2.5 | configs/rl/full_rscb_mc.json | json[policy_parameters.mu] | none |
| cfg-baseline-mu | 2.0 | configs/rl/risk_sensitive_thompson.json | json[policy_parameters.mu] | none |
| cfg-rscb-gamma | 4.0 | configs/rl/full_rscb_mc.json | json[reward_parameters.gamma] | none |
| cfg-baseline-gamma | 6.0 | configs/rl/risk_sensitive_thompson.json | json[reward_parameters.gamma] | none |
| cfg-baseline-cvar-alpha | 0.1 | configs/rl/risk_sensitive_thompson.json | json[policy_parameters.cvar_alpha] | none |
| cfg-policy-values-differing | 11 | tests/test_benchmark_semantics.py | calc[policy_values_differing] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| cfg-policy-keys-differing | 14 | tests/test_benchmark_semantics.py | calc[policy_keys_differing] | venv/bin/python -m pytest tests/test_benchmark_semantics.py |
| cfg-rscb-bypass-flag | true | configs/rl/full_rscb_mc.json | json[policy_parameters.rl_safety_bypass_enabled] | none |
| cfg-baseline-bypass-flag | true | configs/rl/risk_sensitive_thompson.json | json[policy_parameters.rl_safety_bypass_enabled] | none |
| hn-cases | 32 | hard_negative_results.csv | csv[method=full_rscb_mc].case_count | make paper-hard-negative |
| hn-rscb-fp | 0.000 | hard_negative_results.csv | csv[method=full_rscb_mc].false_positive_count | make paper-hard-negative |
| hn-baseline-fp | 0.000 | hard_negative_results.csv | csv[method=risk_sensitive_thompson].false_positive_count | make paper-hard-negative |
| hn-static-abstention-fp | 0.000 | hard_negative_results.csv | csv[method=static_hybrid_with_abstention].false_positive_count | make paper-hard-negative |
| hn-static-hybrid-fp | 24 | hard_negative_results.csv | csv[method=static_hybrid].false_positive_count | make paper-hard-negative |
| hn-rscb-action | policy action no_memory | hard_negative_results.csv | csv[method=full_rscb_mc].notes | make paper-hard-negative |
| hn-baseline-action | policy action no_memory | hard_negative_results.csv | csv[method=risk_sensitive_thompson].notes | make paper-hard-negative |
| abstention-cases | 56 | abstention_results.csv | csv[method=full_rscb_mc].case_count | make paper-abstention |
| abstention-rscb-coverage | 0.000 | abstention_results.csv | csv[method=full_rscb_mc].coverage | make paper-abstention |
| abstention-rscb-correct | 32 | abstention_results.csv | csv[method=full_rscb_mc].correct_abstention_count | make paper-abstention |
| abstention-rscb-wrong | 24 | abstention_results.csv | csv[method=full_rscb_mc].wrong_abstention_count | make paper-abstention |
| abstention-rscb-wrong-rate | 0.428571 | abstention_results.csv | csv[method=full_rscb_mc].wrong_abstention_rate | make paper-abstention |
| abstention-rscb-wrong-pct | 42.9 | abstention_results.csv | calc[wrong_abstention_pct] | make paper-abstention |
| abstention-rscb-action | policy action no_memory | abstention_results.csv | csv[method=full_rscb_mc].notes | make paper-abstention |
| abstention-static-correct | 32 | abstention_results.csv | csv[method=static_hybrid_with_abstention].correct_abstention_count | make paper-abstention |
| abstention-static-wrong | 24 | abstention_results.csv | csv[method=static_hybrid_with_abstention].wrong_abstention_count | make paper-abstention |
| abstention-static-action | abstained below threshold 0.500 | abstention_results.csv | csv[method=static_hybrid_with_abstention].notes | make paper-abstention |
| live-cases | 200 | tests/fixtures/live_200_published_counts.json | json[cases_per_method] | make paper-hot-path |
| live-cases-from-stream | 200 | experiments/run_hot_path_timing.py | calc[events_times_passes] | make paper-hot-path |
| live-rscb-success | 121 | tests/fixtures/live_200_published_counts.json | json[methods.full_rscb_mc.success_count] | none |
| live-baseline-success | 120 | tests/fixtures/live_200_published_counts.json | json[methods.risk_sensitive_thompson.success_count] | none |
| live-rscb-fp | 0 | tests/fixtures/live_200_published_counts.json | json[methods.full_rscb_mc.false_positive_count] | none |
| live-baseline-fp | 0 | tests/fixtures/live_200_published_counts.json | json[methods.risk_sensitive_thompson.false_positive_count] | none |
| live-counts-test | present | tests/test_hot_path_timing.py | test[test_five_passes_reproduce_every_published_count] | venv/bin/python -m pytest tests/test_hot_path_timing.py |
| live-passes | 5 | experiments/run_hot_path_timing.py | calc[live_passes] | make paper-hot-path |
| live-trusted-rscb | 1 | tests/test_hot_path_timing.py | calc[live_bypass(trusted_on)] | venv/bin/python -m pytest tests/test_hot_path_timing.py |
| live-trusted-off | 0 | tests/test_hot_path_timing.py | calc[live_bypass(trusted_off)] | venv/bin/python -m pytest tests/test_hot_path_timing.py |
| live-off-success | 120 | tests/test_hot_path_timing.py | calc[live_bypass(success_off)] | venv/bin/python -m pytest tests/test_hot_path_timing.py |
| manifest-files | 42 | tests/fixtures/paper_smoke_sha256.json | jsonlen[files] | make paper-verify-smoke |
| published-files | 42 | data/paper_published/reports_paper | filecount | venv/bin/python -m pytest tests/test_paper_published_files.py |
| published-files-test | present | tests/test_paper_published_files.py | test[test_every_published_file_has_the_manifest_sha256] | venv/bin/python -m pytest tests/test_paper_published_files.py |
| reproduction-test | present | tests/test_paper_smoke_reproduction.py | test[test_smoke_results_match_golden_manifest] | make paper-verify-smoke |
| config-fail-test | present | tests/test_paper_config_resolution.py | test[test_default_config_from_foreign_cwd_fails_and_writes_nothing] | venv/bin/python -m pytest tests/test_paper_config_resolution.py |
| config-partial-test | present | tests/test_paper_config_resolution.py | test[test_partial_config_dir_fails_for_bandit_ablation_and_reward_sensitivity] | venv/bin/python -m pytest tests/test_paper_config_resolution.py |
| config-content-test | present | tests/test_paper_config_resolution.py | test[test_rl_step_with_a_non_config_file_fails_and_writes_nothing] | venv/bin/python -m pytest tests/test_paper_config_resolution.py |
| report-inputs-test | present | tests/test_paper_report_inputs.py | test[test_a_stale_reward_sensitivity_results_file_does_not_change_the_summary] | venv/bin/python -m pytest tests/test_paper_report_inputs.py |
| evidence-label-test | present | tests/test_evidence_label.py | test[test_four_records_show_their_level_in_record_match_and_get] | venv/bin/python -m pytest tests/test_evidence_label.py |
| target-all-smoke | present | Makefile | target[paper-all-smoke] | make paper-all-smoke |
| target-verify-smoke | present | Makefile | target[paper-verify-smoke] | make paper-verify-smoke |
| target-hot-path | present | Makefile | target[paper-hot-path] | make paper-hot-path |

Reported in the paper and not reproducible here: the p95 latency of 331.466 µs,
and, in the first arXiv version only, the latency comparison between
`full_rscb_mc` and `risk_sensitive_thompson` (section 8). The revised version
reports the latencies as recorded values and draws no comparison from them.

## 11. What is not claimed

- That RSCB-MC retrieves better than the baseline decision policy.
- That the 0 % false-positive rates carry a bound tighter than the ones in
  section 5.
- That any number here describes behaviour in a Codex session.
- That seeds 0 and 1 are independent trials for eight of the ten rows.
