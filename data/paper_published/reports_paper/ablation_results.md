# RSCB-MC Ablation Study Results

## Main table

| variant | status | Recall@1 | Recall@3 | MRR | false_positive_rate | correct_abstention_rate | average_reward | cumulative_reward | regret_proxy_vs_oracle | risk_adjusted_utility | mean_latency_ms | mean_token_cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| full_rscb_mc | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | -0.7935 | -31.74 | 25.84 | -15.7935 | 31.0 | 150.0 |
| minus_hashed_retrieval | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | -0.7935 | -31.74 | 25.84 | -15.7935 | 31.0 | 150.0 |
| minus_failure_family_features | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | -1.0435 | -41.74 | 35.84 | -13.5935 | 26.0 | 125.5 |
| minus_entity_features | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | -0.837375 | -33.495 | 27.595 | -15.287375 | 29.875 | 144.5 |
| minus_session_memory | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | -0.7935 | -31.74 | 25.84 | -15.7935 | 31.0 | 150.0 |
| minus_preference_rules | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable |
| minus_abstention | applicable | 1.0 | 1.0 | 1.0 | 0.175 | 0.0 | -2.195 | -87.8 | 81.9 | -24.545 | 45.0 | 220.0 |
| minus_contextual_bandit | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | -0.8425 | -33.7 | 27.8 | -15.3425 | 30.0 | 145.0 |
| minus_false_positive_penalty | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | -0.7935 | -31.74 | 25.84 | -15.7935 | 31.0 | 150.0 |
| minus_risk_sensitive_objective | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | -0.8455 | -33.82 | 27.92 | -14.3955 | 28.0 | 135.5 |
| minus_token_cost_penalty | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | 0.8045 | 32.18 | -38.08 | -15.1955 | 33.0 | 160.0 |
| minus_safe_override | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable | not_applicable |
| static_hybrid_only | applicable | 1.0 | 1.0 | 1.0 | 0.175 | 0.0 | -1.77 | -70.8 | 64.9 | -20.12 | 20.0 | 180.0 |
| oracle_upper_bound | applicable | 1.0 | 1.0 | 1.0 | 0.0 | 0.05 | -0.1475 | -5.9 | 0.0 | -9.1475 | 10.0 | 90.0 |

## Interpretation notes

- `full_rscb_mc` is always included as the intact replay proxy.
- `oracle_upper_bound` is included only as an offline comparison bound and is not deployable.
- Retrieval metrics are deterministic Stage 08-style Recall/MRR proxies over `queries.jsonl`.
- Reward metrics are Stage 10/11-style deterministic action-conditioned replay proxies over `feedback_replay.jsonl`.

## Unsupported ablations

- `minus_preference_rules`: not_applicable: Stage 10/11 replay and Stage 08 retrieval files do not contain preference-rule overlays, so removing them would not measure an implemented component.
- `minus_safe_override`: not_applicable: the offline RSCB-MC replay policy used by Stage 10/11 does not expose the ranker SafeOverridePolicy state or promotion decisions.

## Offline replay limitation

Logged-feedback replay is an offline proxy, not a true counterfactual guarantee; policy rewards reuse observed feedback labels unless the log contains action-conditional outcomes.
The action-conditioned labels in this script are deterministic proxies from replay metadata, not observed live counterfactual outcomes.
