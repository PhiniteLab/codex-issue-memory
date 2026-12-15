| method | status | false_positive_rate | correct_abstention_rate | unsafe_injection_rate | ambiguous_safe_rate | case_count | false_positive_count | correct_abstention_count | unsafe_injection_count | ambiguous_safe_count | notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| static_hybrid | applicable | 0.75 | 0.0 | 1.0 | 0.0 | 32 | 24 | 0 | 32 | 0 | static hybrid injects top-1 without abstention |
| static_hybrid_with_abstention | applicable | 0.0 | 1.0 | 0.0 | 0.0 | 32 | 0 | 32 | 0 | 0 | abstained below threshold 0.500 |
| thompson | applicable | 0.5 | 0.3125 | 0.5 | 0.1875 | 32 | 16 | 10 | 16 | 6 | policy action high_recall_retrieval; policy action ask_feedback; policy action abstain; policy action high_precision_retrieval; policy action no_memory; policy action top3_summary; policy action top1_resolution |
| linucb | applicable | 0.75 | 0.0 | 1.0 | 0.0 | 32 | 24 | 0 | 32 | 0 | policy action top1_resolution |
| risk_sensitive_thompson | applicable | 0.0 | 1.0 | 0.0 | 0.0 | 32 | 0 | 32 | 0 | 0 | policy action no_memory |
| full_rscb_mc | applicable | 0.0 | 1.0 | 0.0 | 0.0 | 32 | 0 | 32 | 0 | 0 | policy action no_memory |
| oracle_upper_bound | applicable | 0.0 | 1.0 | 0.0 | 0.0 | 32 | 0 | 32 | 0 | 0 | gold label upper bound abstains on no-gold cases |
