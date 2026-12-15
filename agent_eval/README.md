# Offline agent dry-run harness

`agent_eval` is a deterministic proxy harness for paper experiments. It is not a
replacement for the runtime `codex_issue_memory` package/import root.

## Scope

- No real LLM calls.
- No network calls.
- No MCP tool execution.
- Fixed task catalog and deterministic fixture reads.
- Outputs are proxy estimates for local LLM integration planning.

## Tasks

The harness covers five dry-run repair scenarios:

1. `duplicate_mcp_server`
2. `sqlite_schema_missing`
3. `wrong_virtualenv_path`
4. `wrong_pythonpath`
5. `stale_migration`

## Runners

Each runner accepts:

```bash
--dry-run --max-steps 8 --seed 0 --output reports/paper/agent_eval_results.json
```

Runner entrypoints:

```bash
python3 agent_eval/runners/run_agent_without_memory.py --dry-run
python3 agent_eval/runners/run_agent_with_static_memory.py --dry-run
python3 agent_eval/runners/run_agent_with_policy_memory.py --dry-run
python3 agent_eval/runners/run_agent_with_rscb_mc.py --dry-run
```

The `--dry-run` flag is required as an explicit acknowledgement that the result
is a local proxy simulation. Each runner writes JSON plus sibling CSV and
Markdown files using the requested output path.

## Metrics

Per-runner aggregate metrics:

- `task_success`
- `repair_attempts`
- `tool_calls`
- `token_usage`
- `latency_ms`
- `false_memory_injection_count`
- `risk_adjusted_utility`

Utility uses the same paper-facing penalty structure as the context-budget
stage:

```text
utility = success_proxy - mu * false_memory_rate - lambda * normalized_token_cost - eta * normalized_latency
```

Defaults: `mu=2.0`, `lambda=0.1`, `eta=0.05`.
