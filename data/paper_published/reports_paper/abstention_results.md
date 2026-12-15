| method | status | coverage | risk | correct_abstention_rate | wrong_abstention_rate | case_count | answered_count | error_count | correct_abstention_count | wrong_abstention_count | risk_coverage_points | notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| static_hybrid | applicable | 1.0 | 0.571429 | 0.0 | 0.0 | 56 | 56 | 32 | 0 | 0 | 34 | static hybrid injects top-1 without abstention |
| static_hybrid_with_abstention | applicable | 0.0 | 0.0 | 0.571429 | 0.428571 | 56 | 0 | 0 | 32 | 24 | 34 | abstained below threshold 0.500 |
| thompson | applicable | 0.482143 | 0.592593 | 0.285714 | 0.232143 | 56 | 27 | 16 | 16 | 13 | 34 | policy action high_recall_retrieval; policy action ask_feedback; policy action abstain; policy action high_precision_retrieval; policy action no_memory; policy action top3_summary; policy action top1_resolution |
| linucb | applicable | 1.0 | 0.571429 | 0.0 | 0.0 | 56 | 56 | 32 | 0 | 0 | 34 | policy action top1_resolution |
| risk_sensitive_thompson | applicable | 0.0 | 0.0 | 0.571429 | 0.428571 | 56 | 0 | 0 | 32 | 24 | 34 | policy action no_memory |
| full_rscb_mc | applicable | 0.0 | 0.0 | 0.571429 | 0.428571 | 56 | 0 | 0 | 32 | 24 | 34 | policy action no_memory |
| oracle_upper_bound | applicable | 0.428571 | 0.0 | 0.571429 | 0.0 | 56 | 24 | 0 | 32 | 0 | 2 | gold label upper bound abstains on no-gold cases; gold label upper bound |
