# Reward Sensitivity Results

## Best config

Best risk-adjusted utility: `risk_sensitive_thompson / fp1_acc0p5_cab0p5_tok0 (fp=-1.0, accepted=0.5, correct_abstain=0.5, token=0.0)` with utility `-14.982`.

Top configurations by risk-adjusted utility:

| policy_name | config_id | average_reward | false_positive_rate | abstention_rate | mean_token_cost | risk_adjusted_utility |
| --- | --- | --- | --- | --- | --- | --- |
| risk_sensitive_thompson | fp1_acc0p5_cab0p5_tok0 | 0.518 | 0.0 | 0.325 | 155.0 | -14.982 |
| full_rscb_mc | fp1_acc0p5_cab0p5_tok0 | 0.518 | 0.0 | 0.325 | 155.0 | -14.982 |
| risk_sensitive_thompson | fp2p5_acc0p5_cab0p5_tok0 | 0.518 | 0.0 | 0.325 | 155.0 | -14.982 |
| full_rscb_mc | fp2p5_acc0p5_cab0p5_tok0 | 0.518 | 0.0 | 0.325 | 155.0 | -14.982 |
| risk_sensitive_thompson | fp4_acc0p5_cab0p5_tok0 | 0.518 | 0.0 | 0.325 | 155.0 | -14.982 |
| full_rscb_mc | fp4_acc0p5_cab0p5_tok0 | 0.518 | 0.0 | 0.325 | 155.0 | -14.982 |
| risk_sensitive_thompson | fp8_acc0p5_cab0p5_tok0 | 0.518 | 0.0 | 0.325 | 155.0 | -14.982 |
| full_rscb_mc | fp8_acc0p5_cab0p5_tok0 | 0.518 | 0.0 | 0.325 | 155.0 | -14.982 |

## FP penalty trend

| false_positive_penalty | average_reward | cumulative_reward | false_positive_rate | abstention_rate | risk_adjusted_utility |
| --- | --- | --- | --- | --- | --- |
| -1.0 | -2.454028 | -98.161111 | 0.0 | 0.354167 | -17.370694 |
| -2.5 | -2.454028 | -98.161111 | 0.0 | 0.354167 | -17.370694 |
| -4.0 | -2.454028 | -98.161111 | 0.0 | 0.354167 | -17.370694 |
| -8.0 | -2.454028 | -98.161111 | 0.0 | 0.354167 | -17.370694 |

More negative false-positive penalties reduce reported reward for unsafe reuse events. In this replay, false-positive rates are primarily policy/trajectory properties; reward magnitudes mostly shift utility unless they change categorical reward signs.

## Safety/performance trade-off

Lowest false-positive configuration: `risk_sensitive_thompson / fp1_acc0p5_cab0p5_tok0 (fp=-1.0, accepted=0.5, correct_abstain=0.5, token=0.0)` with false-positive rate `0.0`.
Higher accepted and abstention rewards can improve average reward, while larger token penalties and false-positive penalties lower reward for costly or unsafe actions. Risk-adjusted utility applies the requested safety adjustment: `average_reward - 2.0 * false_positive_rate - 0.1 * mean_token_cost`.

## Reward design limitation

Current policy updates consume categorical reward signs/components; therefore reward magnitude changes alter reported utility directly, but may not alter action selection unless they change component signs.
Some requested stress-test points do not satisfy the default conservative reward constraint `gamma > alpha > beta`; they are retained to make sensitivity to weaker false-positive penalties visible.

## Offline replay limitation

Logged-feedback replay is an offline proxy, not a true counterfactual guarantee; policy rewards reuse observed feedback labels unless the log contains action-conditional outcomes.
