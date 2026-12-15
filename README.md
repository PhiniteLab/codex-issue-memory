# codex-issue-memory

**Abstention-aware issue memory for Codex**

![codex-issue-memory cover](assets/cover.png)

`codex-issue-memory` is a local-first MCP server for Codex. It stores recorded fixes, retrieval feedback, preferences, and guardrails in SQLite so repeated failures can be checked against earlier fixes before they are debugged from scratch.

## What it is, and what it is not

It is a memory that sits next to Codex. When a failure looks familiar, Codex asks it for a prior fix with the `issue_match` tool; after a fix is confirmed, Codex can write it back with `issue_record_resolution`. Each stored fix and each match carries an `evidence` label that says what the recording caller reported (see below). Everything lives in a local SQLite database under your home directory, and the server runs on your machine over stdio.

- **A retrieval step that can say no.** A lookup returns `match`, `ambiguous`, or `abstain`. An abstention is a normal result and means "debug this fresh".
- **An evidence label, not a check.** Every match, search result, stored episode and `issue_record_resolution` response carries `evidence.level` (`none`, `command_reported`, `output_reported`, or `command_and_output_reported`) and `evidence.server_checked`, which is always `false`. The level says whether the caller reported a verification command and/or its output when it recorded the fix. The server runs nothing, and the stored `outcome: "verified"` is the caller's statement. Details: [`docs/USAGE.md`](docs/USAGE.md#evidence-label).
- **Feedback-informed ranking.** Accepted and rejected candidates are recorded as feedback and update the ranking statistics. No claim is made here about how much this improves retrieval.
- **Local and private by default.** The server runs on your machine over stdio and writes to local files; it is not a hosted service. Secrets are redacted before they are stored (see [Security and privacy](#security-and-privacy)).

It is not:

- a cloud service or a hosted memory,
- a check that a fix is correct: the server does not verify that a recorded fix was verified, and what it returns is reference data for the agent, not an instruction,
- a system with demonstrated gains from strategy selection: in the registered configuration the strategy-selection overlay is observation-only (shadow), the research controller described below is shadow-only and off by default, and no performance gain is claimed,
- a Windows-native or macOS tool: Linux and WSL 2 are the supported environments ([Supported environments](#supported-environments)).

## Quick start

Requirements: Linux or WSL 2, `bash`, `git`, `python3` with `venv` and `pip`, and `rsync` (the installer refuses to run without it). Python 3.10 or newer.

```bash
git clone https://github.com/PhiniteLab/codex-issue-memory.git
cd codex-issue-memory
bash install.sh --dry-run          # print every action, write nothing
bash install.sh                    # install the application only
bash install.sh --register-codex   # also register the MCP server with Codex
```

**By default `install.sh` registers nothing.** It copies the bundle into the install root (`~/infra/codex-issue-memory`), builds a virtual environment there, writes `config/install.env`, and creates or upgrades the SQLite database under `~/.local/share/codex-issue-memory`. It does not edit `~/.codex` and does not touch the crontab. Both are explicit choices:

| Flag | Effect |
| --- | --- |
| `--register-codex` | Add the `issue_memory` MCP server to `$CODEX_HOME/config.toml` and a short workflow block to `$CODEX_HOME/AGENTS.md`. Both blocks are marked, the previous files are kept as timestamped backups, and an existing unmarked `[mcp_servers.issue_memory]` table aborts the registration without changes. |
| `--no-agents-md` | With `--register-codex`, leave `AGENTS.md` alone. |
| `--enable-backup` | Add one crontab entry (tagged `# codex-issue-memory backup`) that runs `scripts/run_backup.sh`. |
| `--dry-run` | Print the actions and write nothing. |
| `--help` | Show the usage text. |

Exit status: `0` success, `1` refused or failed, `2` unknown flag (nothing is written), `3` everything installed but the requested cron entry could not be added.

The copy into the install root uses `rsync --delete`, so the installer refuses an existing install root that is not empty and has no `.codex-issue-memory-install` marker. If such a directory is an earlier install of this tool, run `touch "$INSTALL_ROOT/.codex-issue-memory-install"` and rerun. Install, data, state, and Codex locations can be changed with environment variables; see [`docs/INSTALLATION.md`](docs/INSTALLATION.md).

Check the install (and, after `--register-codex`, restart Codex first):

```bash
bash ~/infra/codex-issue-memory/scripts/verify_install.sh
```

Uninstall:

```bash
bash uninstall.sh --dry-run      # print what would be removed
bash uninstall.sh                # remove the registration, the cron line and the install root; keep the data
bash uninstall.sh --purge-data   # also delete the data, state and backup directories
```

`uninstall.sh` removes only the marked blocks in `config.toml` and `AGENTS.md`, the tagged crontab line, and an install root that holds the marker. Your data stays unless you pass `--purge-data`.

For a checkout without the installer (`pip install -e .[dev]`, `init-db`, running the server by hand), see the manual setup in [`docs/INSTALLATION.md`](docs/INSTALLATION.md).

## How retrieval decides

```text
Failure excerpt
  ↓
Normalize into a query profile
  ↓
Retrieve candidates from SQLite (full-text, variant fingerprints, optional dense n-gram signal)
  ↓
Rank, then decide: match / ambiguous / abstain
  ↓
Return compact guidance through MCP
  ↓
Record feedback and verified reusable fixes
```

- **`match`:** the top candidate scores above the accept threshold, is specific enough to the failure, and is either clearly ahead of the runner-up or clearly more specific to the context.
- **`ambiguous`:** the top candidate scores above the weak threshold but does not meet the conditions for a match (for example, it is below the accept threshold or too close to the runner-up). Compare the top candidates with `issue_get`.
- **`abstain`:** nothing scores above the weak threshold, or the best candidate is not specific enough. No candidate is returned; debug fresh.

The thresholds are configurable (`ISSUE_MEMORY_MATCH_ACCEPT_THRESHOLD`, `ISSUE_MEMORY_MATCH_WEAK_THRESHOLD`, `ISSUE_MEMORY_AMBIGUITY_MARGIN`; see [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md)). The decision code is `src/codex_issue_memory/retrieval/decision.py`; the ranking pipeline is described in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and [`docs/USAGE.md`](docs/USAGE.md).

## MCP tools

Twelve tools, grouped as follows. Arguments, return values, the Python API (`IssueMemoryApp`), and the maintenance CLI are in [`docs/USAGE.md`](docs/USAGE.md).

| Group | Tools |
| --- | --- |
| Retrieval and inspection | `issue_match`, `issue_get`, `issue_search`, `issue_recent` |
| Write-back and feedback | `issue_record_resolution`, `issue_feedback` |
| Preferences and guardrails | `issue_set_preference`, `issue_list_preferences`, `issue_guardrails` |
| Operations and review | `issue_metrics`, `issue_review_queue`, `issue_review_resolve` |

The maintenance CLI is `issue-memory-maint` (schema, backups, health checks, telemetry, benchmarks, review queue); `issue-memory-maint --help` lists everything.

## Security and privacy

The stored memory is treated as untrusted data: it is text that earlier sessions wrote from terminal output, files, and web pages, and a later session must not follow it as an instruction. The AGENTS block written by `--register-codex` and the `issue_match` tool description say so.

- **Secrets are redacted at write.** Inline tokens, passwords, keys, and similar values are removed from stored free-text fields and from the logged query before they reach the database (`ISSUE_MEMORY_ENABLE_REDACTION`, on by default). A secret with no recognisable shape is not detected.
- **Rows written before redaction existed are not rewritten.** No command rewrites stored rows, and older backups still hold what they held.
- **Files are private when created.** The data, state, log, and backup directories are created with mode 0700, and the database, its backups, and their manifests with 0600, best effort. Existing files and directories keep their modes.
- **No caller authentication.** Any process that can start the server over stdio can call every tool.

The full list of threat classes, with mitigation, residual risk, and the test for each, is in [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md). To report a vulnerability, see [`SECURITY.md`](SECURITY.md).

## Upgrading

The current schema is v15 (migration `015_rl_storage_logging` adds five tables for experiment and policy logging and alters no existing table). Migrations run automatically when the store is opened. Before they run on a database that holds data, a full snapshot is written to the backup directory; if that backup cannot be written, the upgrade is aborted and the database stays at its old version.

`issue-memory-maint schema-version` is read-only: it opens the database with `mode=ro`, applies nothing, writes no backup, and creates no file. Use it to see what an upgrade would do before you start a newer release. Rollback steps and the details are in [`docs/UPGRADING.md`](docs/UPGRADING.md).

## Research module: RSCB-MC

RSCB-MC is the risk-sensitive contextual bandit memory controller of the accompanying paper. It lives in `src/codex_issue_memory/rl/`, is evaluated offline, and is not wired into the server's runtime decisions. An opt-in shadow mode (`ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW`, off by default) logs the action it would take for each logged match without applying it, and the `issue_match` response is identical with the flag on or off. Nothing in this repository claims that RSCB-MC retrieves better than the baseline decision policy. What the published results do and do not show is in [`docs/paper/EVIDENCE.md`](docs/paper/EVIDENCE.md). See [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md#experimental-research-module-rscb-mc-shadow-mode) and the [Paper Pipeline](#paper-pipeline) below for what the paper's results are and how much of them can be regenerated here.

## Supported environments

Linux and WSL 2 are supported. Native Windows is not, and macOS is unverified. Keep the live database on the Linux or WSL filesystem, not under `/mnt/c`. Details: [`docs/COMPATIBILITY.md`](docs/COMPATIBILITY.md).

## Troubleshooting

- **Codex does not show `issue_memory`:** the installer registers nothing unless you passed `--register-codex`. Register, restart Codex, and verify exactly one live `[mcp_servers.issue_memory]` block in `~/.codex/config.toml`.
- **Install refused:** read the message. The usual causes are a missing `rsync`, or an install root that is not empty and has no `.codex-issue-memory-install` marker (see Quick start).
- **Dependency installation fails:** confirm network access and that `PYTHON_BIN` (default `python3`) can create a virtual environment. `SKIP_DEP_INSTALL=1` installs the package without its dependencies, so the server will not start until they are present.
- **Weak retrieval quality:** pass a short meaningful error excerpt plus the command, file path, and project scope.
- **DB path or permission issues:** keep the writable DB under local Linux or WSL storage such as `~/.local/share/codex-issue-memory`.

## Documentation

Start with [`docs/README.md`](docs/README.md). Key documents:

- [`docs/INSTALLATION.md`](docs/INSTALLATION.md) and [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md): install, flags, environment variables
- [`docs/USAGE.md`](docs/USAGE.md): tools, Python API, maintenance CLI
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md): backups, restore, logs, health checks
- [`docs/UPGRADING.md`](docs/UPGRADING.md): schema versions, the pre-migration backup, rollback
- [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md) and [`SECURITY.md`](SECURITY.md): security
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): modules, request flow, storage
- [`docs/OWNER_KEY_CONTRACT.md`](docs/OWNER_KEY_CONTRACT.md) and [`docs/ORCHESTRATION_STDIO_REUSE_CHECKLIST.md`](docs/ORCHESTRATION_STDIO_REUSE_CHECKLIST.md): one server per main Codex conversation
- [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md), [`docs/RELEASING.md`](docs/RELEASING.md), [`docs/ROADMAP.md`](docs/ROADMAP.md)

## Repository layout

```text
src/codex_issue_memory/             MCP runtime, services, storage, matching, maintenance
src/codex_issue_memory/rl/          RSCB-MC research module (offline; shadow mode only at runtime)
src/codex_issue_memory/sql/         SQLite migrations packaged with the runtime
scripts/                            install, registration, backup, and verification helpers
docs/                               public and contributor documentation
templates/                          reference snippets and plugin-wrapper examples
skills/                             bundled reference skill content
tests/                              regression, lifecycle, diagnostics, and benchmark tests
data/, configs/, experiments/       seed data and configuration for the paper pipeline
.codex-plugin/, .mcp.json           local/custom plugin-wrapper metadata (reference, not the live registration)
```

## Related repositories

[`PhiniteLab/rl-developer-memory`](https://github.com/PhiniteLab/rl-developer-memory) is a separate, public MCP memory server for Codex. By its own description it is an "RL & control-aware MCP memory system for structured experiment tracking, theory audit, and safe pattern reuse": it stores debugging knowledge in SQLite like this project and adds an optional audit layer for reinforcement-learning and control experiments. `codex-issue-memory` is the general-purpose coding-agent memory, and the paper's RSCB-MC controller ships here as a shadow-mode research module. The two are independent projects with different Python packages and no code coupling.

## Contributing

Contributions improving install clarity, retrieval quality, operational safety, and validation are welcome. See [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

## Paper Pipeline

This repository carries the code behind the paper *Learning When to Remember:
Risk-Sensitive Contextual Bandits for Abstention-Aware Memory Retrieval in
LLM-Based Coding Agents* (arXiv:2604.27283, DOI
[10.48550/arXiv.2604.27283](https://doi.org/10.48550/arXiv.2604.27283)).
RSCB-MC, the risk-sensitive contextual bandit memory controller of the paper, is
a research module: it lives in `src/codex_issue_memory/rl/` and is evaluated
offline only. It is not wired into the MCP server's runtime decisions. An opt-in
shadow mode (`ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW`, off by default) logs the
action it would take for each logged match on the live path without applying
it; see [docs/CONFIGURATION.md](docs/CONFIGURATION.md#experimental-research-module-rscb-mc-shadow-mode).
What the published results do and do not show, with the file or test behind each statement, is in [docs/paper/EVIDENCE.md](docs/paper/EVIDENCE.md).

The benchmark and reporting pipeline is exposed through `make` targets. The
Python package/import root remains `codex_issue_memory`; these targets only run
local deterministic experiment scripts and write artifacts under
`reports/paper` (generated output, ignored by git). For environments that
already installed the package entry points, the same surface is also exposed as
`issue-memory-paper`, which keeps paper-only commands separate from the
operational `issue-memory-maint` CLI. The pipeline needs a source checkout, and
`pip install -e '.[paper]'` adds `matplotlib` for the figures only.

```bash
make paper-build-smoke
make paper-build-full
make paper-validate-data
make paper-retrieval
make paper-paraphrase
make paper-hard-negative
make paper-abstention
make paper-algorithm-comparison
make paper-bandit
make paper-reward-sensitivity
make paper-ablation
make paper-context-budget
make paper-agent-dry-run
make paper-report
make paper-plots
make paper-hot-path
```

`make paper-hot-path` is separate from the paper pipeline: it is a new, dated
timing measurement over a reconstruction of the live-200 stream, labelled as not
comparable to the paper's latency (details in
[docs/paper/EVIDENCE.md](docs/paper/EVIDENCE.md#8-the-live-200-table)).

Run the complete smoke pipeline:

```bash
make paper-all-smoke
```

Run the full benchmark pipeline over `data/paper_benchmark` with multi-seed
algorithm/replay summaries:

```bash
make paper-all-full
```

The numbers produced by `make paper-all-smoke` come from the small committed
seed dataset (`data/paper_seed`) with seeds 0 and 1. The paper's offline
evaluation is this smoke-scale run: `make paper-verify-smoke` regenerates its 42
result files and checks them against the sha256 manifest of the published result
files, byte for byte. The 42 published files themselves (the arXiv v1 results) are in
`data/paper_published/reports_paper`, so anyone can compare them with the regenerated ones. Eight of the ten compared methods ignore
the seed, and the sample is 40 replay events. The 200-case live hot-path table is
those 40 events replayed five times; its counts are reproduced by
`tests/test_hot_path_timing.py`, and its latencies are not: the script that
produced them is not in this repository. The figures need `matplotlib` and are not
byte-compared.
`make paper-all-full` is a larger run over `data/paper_benchmark` that the paper
did not report. None of these runs is evidence that RSCB-MC performs better than
the baseline retrieval policy.

Check that the smoke results reproduce byte for byte:

```bash
make paper-verify-smoke
```

This regenerates the seed data and the smoke result files into a temporary
directory, writes nothing into the checkout, and compares every file with the
sha256 manifest in `tests/fixtures/paper_smoke_sha256.json`; a second test checks that
the committed files in `data/paper_published/reports_paper` have the same checksums.
It also runs as part of the test suite. The plot report and the figures are outside the
manifest because they depend on `matplotlib`.

Useful overrides:

```bash
make paper-all-smoke PYTHON=venv/bin/python OUTPUT_DIR=reports/paper SEEDS=0,1
make paper-all-full PYTHON=venv/bin/python FULL_SEEDS=0,1,2,3,4,5,6,7,8,9
```

Equivalent installed CLI examples:

```bash
issue-memory-paper build-smoke --seed 0 --output-dir data/paper_seed
issue-memory-paper validate-data --data-dir data/paper_seed --data-scale smoke
issue-memory-paper retrieval --data-dir data/paper_seed --output-dir reports/paper --seed 0
issue-memory-paper agent-dry-run --data-dir data/paper_seed --output-dir reports/paper --seed 0 --max-steps 8
issue-memory-paper report --output-dir reports/paper
issue-memory-paper plots --output-dir reports/paper
```

The paper pipeline is offline: no network calls and no live LLM calls are made by
the seed/full benchmark scripts. See [`docs/paper/REPRODUCIBILITY.md`](docs/paper/REPRODUCIBILITY.md)
for the reproducibility notes.

## Citation

If you use this software or the accompanying paper, cite the entry in [`CITATION.cff`](CITATION.cff) (GitHub shows it under "Cite this repository"): *Learning When to Remember: Risk-Sensitive Contextual Bandits for Abstention-Aware Memory Retrieval in LLM-Based Coding Agents*, arXiv:2604.27283, DOI [10.48550/arXiv.2604.27283](https://doi.org/10.48550/arXiv.2604.27283).

## License

MIT. See [`LICENSE`](LICENSE).
