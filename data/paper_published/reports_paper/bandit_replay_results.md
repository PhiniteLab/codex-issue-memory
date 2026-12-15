# Bandit Replay and Learning Curve Results

## Main table

| policy_name | cumulative_reward | regret_proxy_vs_oracle | false_positive_rate | abstention_rate | verified_reuse_rate | false_positive_adaptation_delta |
| --- | --- | --- | --- | --- | --- | --- |
| epsilon_greedy | -49.818 [-50.990, -48.645] | 43.918 [42.745, 45.090] | 0.087 [0.075, 0.100] | 0.038 [0.025, 0.050] | 0.213 [0.200, 0.225] | 0.175 [0.150, 0.200] |
| ucb1 | -35.865 [-35.865, -35.865] | 29.965 [29.965, 29.965] | 0.025 [0.025, 0.025] | 0.075 [0.075, 0.075] | 0.175 [0.175, 0.175] | 0.050 [0.050, 0.050] |
| thompson | -52.315 [-56.355, -48.275] | 46.415 [42.375, 50.455] | 0.025 [0.025, 0.025] | 0.212 [0.175, 0.250] | 0.200 [0.175, 0.225] | 0.050 [0.050, 0.050] |
| linucb | -76.775 [-76.775, -76.775] | 70.875 [70.875, 70.875] | 0.100 [0.100, 0.100] | 0.175 [0.175, 0.175] | 0.150 [0.150, 0.150] | 0.200 [0.200, 0.200] |
| risk_sensitive_thompson | -33.700 [-33.700, -33.700] | 27.800 [27.800, 27.800] | 0.000 [0.000, 0.000] | 0.375 [0.375, 0.375] | 0.225 [0.225, 0.225] | 0.000 [0.000, 0.000] |
| full_rscb_mc | -31.740 [-31.740, -31.740] | 25.840 [25.840, 25.840] | 0.000 [0.000, 0.000] | 0.350 [0.350, 0.350] | 0.250 [0.250, 0.250] | 0.000 [0.000, 0.000] |
| oracle_upper_bound | -5.900 [-5.900, -5.900] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.250 [0.250, 0.250] | 0.000 [0.000, 0.000] |

## Learning curve artifacts

- `bandit_learning_curve.csv`: one row per policy/seed/episode.
- `bandit_learning_curve_ci.csv`: per-episode bootstrap mean confidence intervals across seeds.

## False-positive adaptation

False-positive adaptation delta is the second-half false-positive rate minus the first-half false-positive rate for each policy/seed, averaged over seeds. Negative values indicate fewer false positives later in replay.
- Lowest false-positive policy: risk_sensitive_thompson
- Lowest false-positive rate: 0.0
- risk_sensitive_thompson false-positive rate: 0.0
- full_rscb_mc false-positive rate: 0.0

## Oracle regret proxy

- Best cumulative-reward policy: oracle_upper_bound
- Full RSCB-MC oracle gap: 25.84

## Offline replay limitation

Logged-feedback replay is an offline proxy, not a true counterfactual guarantee; policy rewards reuse observed feedback labels unless the log contains action-conditional outcomes.
Action-conditioned rewards are deterministic replay proxies, not observed live counterfactual outcomes.
