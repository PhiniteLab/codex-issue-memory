# Stage 14 — Context Budget and Agent Dry-Run Proxies

Status: deterministic offline proxy evaluation stage.
Package/import root remains `codex_issue_memory`; `agent_eval` is an offline harness package and does not replace it.
No network calls and no real LLM calls are made by this stage.

Context-budget outputs:
- `context_budget_results.csv`
- `context_budget_results.json`
- `context_budget_results.md`

Agent dry-run outputs:
- `agent_eval_results.csv`
- `agent_eval_results.json`
- `agent_eval_results.md`

Research/audit notes:
- Metrics are proxies for paper-facing analysis, not measured LLM behavior.
- Token and latency estimates are deterministic local formulas over JSONL fixtures.
- Dry-run runners simulate repair planning over fixed task contracts and fixed seeds.
- False-memory influence is penalized explicitly in risk-adjusted utility.

Limitation:
- Local LLM integration should replace proxy success estimates with measured model outcomes while retaining the same I/O contract.
