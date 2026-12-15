| method | status | Recall@1 original | Recall@1 paraphrase | MRR original | MRR paraphrase | paraphrase_drop_percent | misleading_paraphrase_false_positive_rate | original_query_count | paraphrase_query_count | notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| lexical_only | applicable | 1.0 | 0.78125 | 1.0 | 0.840278 | 21.875 | 0.0 | 24 | 96 | deterministic in-memory adapter |
| static_hybrid | applicable | 1.0 | 0.802083 | 1.0 | 0.850694 | 19.791667 | 0.0 | 24 | 96 | deterministic in-memory adapter |
| static_hybrid_with_abstention | applicable | 1.0 | 0.510417 | 1.0 | 0.520833 | 48.958333 | 0.0 | 24 | 96 | deterministic in-memory adapter; abstained below cutoff 0.250 |
| full_system | applicable | 1.0 | 0.510417 | 1.0 | 0.520833 | 48.958333 | 0.0 | 24 | 96 | deterministic in-memory adapter; abstained below cutoff 0.250 |
| oracle_upper_bound | applicable | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 24 | 96 | gold label upper bound |
| full_rscb_mc | applicable | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 24 | 96 | RSCB-MC controller over full-system candidates |
