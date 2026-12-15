| runner | status | task_count | task_success | repair_attempts | tool_calls | token_usage | latency_ms | false_memory_injection_count | risk_adjusted_utility | notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| without_memory | proxy_evaluated | 5 | 0.6 | 1.4 | 4.0 | 196.0 | 18.0 | 0 | 0.534 | dry-run baseline with no injected memory |
| static_memory | proxy_evaluated | 5 | 0.8 | 1.4 | 5.0 | 287.0 | 39.04 | 1 | 0.296311 | dry-run static memory injection from fixed fixtures |
| policy_memory | proxy_evaluated | 5 | 1.0 | 1.0 | 6.0 | 250.8 | 31.28 | 0 | 0.910965 | dry-run policy-gated memory injection |
| rscb_mc | proxy_evaluated | 5 | 1.0 | 1.0 | 5.8 | 272.2 | 36.024 | 0 | 0.902215 | dry-run risk-sensitive contextual bandit proxy |
