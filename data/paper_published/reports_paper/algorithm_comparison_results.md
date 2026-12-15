# Algorithm Comparison Results

## Main table

| method | average_reward | cumulative_reward | success_count | success_rate | safe_abstention_count | safe_abstention_rate | regret_proxy_vs_oracle | false_positive_rate | abstention_rate | mean_token_cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| lexical_only | -1.770 [-1.770, -1.770] | -70.800 [-70.800, -70.800] | 20.000 [20.000, 20.000] | 0.500 [0.500, 0.500] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 64.900 [64.900, 64.900] | 0.175 [0.175, 0.175] | 0.000 [0.000, 0.000] | 180.000 [180.000, 180.000] |
| static_hybrid | -1.770 [-1.770, -1.770] | -70.800 [-70.800, -70.800] | 20.000 [20.000, 20.000] | 0.500 [0.500, 0.500] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 64.900 [64.900, 64.900] | 0.175 [0.175, 0.175] | 0.000 [0.000, 0.000] | 180.000 [180.000, 180.000] |
| static_hybrid_with_abstention | -0.834 [-0.834, -0.834] | -33.350 [-33.350, -33.350] | 14.000 [14.000, 14.000] | 0.350 [0.350, 0.350] | 6.000 [6.000, 6.000] | 0.150 [0.150, 0.150] | 27.450 [27.450, 27.450] | 0.025 [0.025, 0.025] | 0.750 [0.750, 0.750] | 60.000 [60.000, 60.000] |
| epsilon_greedy | -1.245 [-1.275, -1.216] | -49.818 [-50.990, -48.645] | 21.500 [21.000, 22.000] | 0.538 [0.525, 0.550] | 3.500 [3.000, 4.000] | 0.087 [0.075, 0.100] | 43.918 [42.745, 45.090] | 0.087 [0.075, 0.100] | 0.300 [0.275, 0.325] | 142.250 [137.500, 147.000] |
| ucb1 | -0.897 [-0.897, -0.897] | -35.865 [-35.865, -35.865] | 22.000 [22.000, 22.000] | 0.550 [0.550, 0.550] | 6.000 [6.000, 6.000] | 0.150 [0.150, 0.150] | 29.965 [29.965, 29.965] | 0.025 [0.025, 0.025] | 0.500 [0.500, 0.500] | 118.000 [118.000, 118.000] |
| thompson | -1.308 [-1.409, -1.207] | -52.315 [-56.355, -48.275] | 21.500 [20.000, 23.000] | 0.537 [0.500, 0.575] | 6.000 [6.000, 6.000] | 0.150 [0.150, 0.150] | 46.415 [42.375, 50.455] | 0.025 [0.025, 0.025] | 0.388 [0.325, 0.450] | 164.500 [161.000, 168.000] |
| linucb | -1.919 [-1.919, -1.919] | -76.775 [-76.775, -76.775] | 15.000 [15.000, 15.000] | 0.375 [0.375, 0.375] | 3.000 [3.000, 3.000] | 0.075 [0.075, 0.075] | 70.875 [70.875, 70.875] | 0.100 [0.100, 0.100] | 0.500 [0.500, 0.500] | 161.000 [161.000, 161.000] |
| risk_sensitive_thompson | -0.843 [-0.843, -0.843] | -33.700 [-33.700, -33.700] | 24.000 [24.000, 24.000] | 0.600 [0.600, 0.600] | 7.000 [7.000, 7.000] | 0.175 [0.175, 0.175] | 27.800 [27.800, 27.800] | 0.000 [0.000, 0.000] | 0.375 [0.375, 0.375] | 145.000 [145.000, 145.000] |
| full_rscb_mc | -0.794 [-0.794, -0.794] | -31.740 [-31.740, -31.740] | 25.000 [25.000, 25.000] | 0.625 [0.625, 0.625] | 7.000 [7.000, 7.000] | 0.175 [0.175, 0.175] | 25.840 [25.840, 25.840] | 0.000 [0.000, 0.000] | 0.350 [0.350, 0.350] | 150.000 [150.000, 150.000] |
| oracle_upper_bound | -0.148 [-0.148, -0.148] | -5.900 [-5.900, -5.900] | 27.000 [27.000, 27.000] | 0.675 [0.675, 0.675] | 7.000 [7.000, 7.000] | 0.175 [0.175, 0.175] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.500 [0.500, 0.500] | 90.000 [90.000, 90.000] |

## Mean ± 95% CI

All metric cells above are formatted as mean [95% CI] across deterministic replay seeds.

## Oracle gap

Full RSCB-MC cumulative-reward oracle gap: 25.84.

## RSCB-MC policy differences

- RSCB-MC vs Thompson cumulative-reward difference: 20.575 [16.535, 24.615]
- RSCB-MC vs LinUCB cumulative-reward difference: 45.035 [45.035, 45.035]
- RSCB-MC vs static_hybrid_with_abstention cumulative-reward difference: 1.610 [1.610, 1.610]

## Case success counts

- Full RSCB-MC succeeded on 50.0 of 80.0 replay cases across all reported seeds (success rate 0.625).
A success is counted as accepted/verified memory reuse or safe abstention. Safe abstention includes explicit abstain cases and abstaining instead of injecting on replay-labeled false-positive cases. `correct_abstention_count` is narrower and counts only cases whose expected decision is `abstain`.

## False-positive safety interpretation

Acceptance criterion met: RSCB-MC or risk_sensitive_thompson is better than or equal to vanilla thompson on false_positive_rate.
- Thompson false_positive_rate: 0.025
- risk_sensitive_thompson false_positive_rate: 0.0
- full_rscb_mc false_positive_rate: 0.0

## Offline replay limitation

Logged-feedback replay is an offline proxy, not a true counterfactual guarantee; policy rewards reuse observed feedback labels unless the log contains action-conditional outcomes.
The action-conditioned labels in this script are deterministic proxies from replay metadata, not observed live counterfactual outcomes.
