# Changelog

All notable changes to this project are documented in this file, newest first.
Dates are git commit dates.

The format is intentionally simple and human-readable.

## 0.3.0 (2026-12-16)

### Added

- the code and offline pipeline of the paper arXiv:2604.27283 (risk-sensitive contextual-bandit memory controller, `RSCB-MC`): the `rl/` and `evaluation/` packages, the `issue-memory-paper` CLI, `experiments/`, `configs/`, the smoke seed data in `data/paper_seed`, `make paper-*` targets and a reproduction test of the offline smoke results
- schema version 15 (migration `015_rl_storage_logging`): tables that log RL decisions and rewards
- a database backup before any pending migration is applied, so an upgrade can be rolled back; upgrades are serialised and backup pruning never touches the live database
- `RSCB-MC` shadow mode: records what the controller would have chosen, for later study. It is off by default and turns on only for an explicit truthy `ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW`
- install contract: a default `install.sh` no longer touches `~/.codex` or the crontab; Codex registration is opt-in (`--register-codex`), `--dry-run` prints every action and writes nothing, unknown flags exit 2, and the new `uninstall.sh` keeps stored data unless `--purge-data` is given
- `scripts/register_codex.py` writes `config.toml` and `AGENTS.md` atomically with a backup, refuses unmarked or broken blocks, is idempotent and supports `--remove`. It writes its block before the first table of `config.toml` and moves an older end-of-file block there on re-register; a whole table another tool (for example `codex mcp add`) added inside the markers is moved out after the closing marker and kept byte for byte, by re-register and by `--remove`. A setting inside the tool's own tables, or a foreign table before them, still stops the run with nothing written
- `docs/THREAT_MODEL.md`: what is stored, trust boundaries, mitigations and the residual risks
- one version authority (`pyproject.toml`), checked by `tests/test_version_consistency.py`; `codex_issue_memory.__version__` and `agent_eval.__version__` derive from it
- an evidence label on stored fixes: `issue_match` matches, `issue_search` results, `issue_get` episodes and the `issue_record_resolution` response carry `evidence.level` (`none`, `command_reported`, `output_reported`, `command_and_output_reported`) and `evidence.server_checked` (always `false`), computed at read time from the stored verification command and output, with no schema change; the stored `outcome: "verified"` is kept for compatibility and documented as the caller's statement (`tests/test_evidence_label.py`)
- `docs/paper/EVIDENCE.md`: what the published results do and do not show, with the file or test behind each statement, and `tests/test_evidence_claims.py`, which re-checks the numbers on that page against regenerated output
- `tests/test_benchmark_semantics.py`: pins that `full_rscb_mc` and `risk_sensitive_thompson` are one policy class with two parameter sets, that eight of the ten compared methods ignore the seed, that the one-event lead of `full_rscb_mc` is the trusted-injection bypass, that 7 of the 40 replay events can produce a false positive, and that the server's shadow mode cannot reach the bypass
- `tests/test_hot_path_timing.py` and `tests/fixtures/live_200_published_counts.json`: five passes over the 40 replay events reproduce every non-timing number of the published live-200 table; `make paper-hot-path` (`experiments/run_hot_path_timing.py`) measures latency anew over that stream and labels the result as a separate, dated measurement, not the paper's number
- `data/paper_published/reports_paper`: the 42 result files of the arXiv v1 release, byte for byte, so the byte-for-byte claim can be checked against files in this repository; `tests/test_paper_published_files.py` compares them with the sha256 manifest
- `scripts/check_release.py` and `tests/test_release_check.py`: the release check as a script that also runs locally (see `docs/RELEASING.md`)
- continuous integration with lint, type check, shell check, tests with a coverage floor, a dependency audit, a package build with metadata check, and a release workflow that runs only for a `v*` tag after those checks pass

### Changed

- database, backup and state files are created with owner-only modes (`0600` / `0700`, best effort)
- `issue-memory-maint schema-version` is read-only, and on a database that has a `-wal` file it reads a private copy, so it creates no file
- backup pruning deletes only backups this tool wrote for the same database, oldest first by the timestamp in the name, and never the backup just written; a symlinked database path is resolved, so the lock, the fingerprint and `schema-version` agree
- the migration lock is taken only when a migration is pending, waits at most 30 seconds, and `restore-backup` takes it too; each migration commits together with its ledger row; the 50 ms wait of the shadow write covers opening the connection
- `restore-backup` verifies the source read-only first, never lets its safety backup prune the source, and leaves the live database unchanged on any refusal
- `install.sh` and `uninstall.sh` judge every root by its real path: `/`, the home directory and its parents are refused, and so are a data, state or backup root and `CODEX_HOME` inside the install root; a legacy data root is adopted only when it holds nothing but the database files and backups; `--purge-data` refuses a symlinked root however it is spelled; `install.env` is written shell-quoted, so a path is never run as code; a failed install step exits 1
- the cron installer touches only the line that ends in `# codex-issue-memory backup`
- Codex registration counts a marker only as a line of its own; content another tool put inside the block stops registration and removal instead of being deleted; a file that changed during the run is not overwritten; CRLF files round-trip
- the end-to-end MCP reuse harness checks that the server interpreter has the `mcp` package before it starts and reports a server that exited at once, instead of waiting out a timeout
- `tomli` is a dependency on Python 3.10
- a missing paper or RL config file or directory is an error that names the path, and so is an RL config directory that lacks the file of a method the algorithm-comparison, bandit, ablation or reward-sensitivity step runs; before, the experiments fell back to built-in defaults (when the config was not found relative to the working directory, 18 of the 42 published result files changed from another directory, with exit code 0: measured once before this change, no test pins the count). From the repository root the outputs are unchanged (`tests/test_paper_config_resolution.py`)
- a paper or RL config file that is present but is not a config is an error too: a method config must be a JSON object whose `method_name` is its file name and which has `policy_parameters` and `reward_parameters` objects (a second file for one method is refused), a paper config needs `method_name` and `thresholds`, and the oracle row requires `reward_default.json` in every step; before, such a file was read as an empty config and the step ran on built-in defaults with exit code 0 (`tests/test_paper_config_resolution.py`). Nothing is written when the check fails, and the outputs from the repository root are unchanged
- `docs/paper/EVIDENCE.md`: every number in the prose is the value of a claims-table row (computed by the helper of the test that pins it, where there is one) or is listed as not pinned with its reason; the default config paths are described as relative to the working directory; the one-decision lead is stated as a property of the published event order; `tests/test_evidence_claims.py` checks all of it; the page scopes its statements about the paper to the first arXiv version and says what the revised version states instead (the `SafetyOverride` and trusted-injection definition, no latency ordering), and `tests/test_benchmark_semantics.py` pins the replay lead at event level (one differing event, its action and its reason)
- `docs/paper/REPRODUCIBILITY.md`: states the working directory, the interpreter choice and the Python versions (3.10 and 3.12) on which the byte-for-byte reproduction was checked
- the release workflow fetches every tag and runs `scripts/check_release.py`: the tag's version must be the first numbered section of `CHANGELOG.md` and `RELEASE_NOTES.md`, the section must not be marked as skipped or carry the Unreleased opening paragraph, and the version must be higher than every other `v*` tag
- the README subtitle is "Abstention-aware issue memory for Codex", and the documentation says "recorded" or "caller-reported" where it said "verified": the server does not check a fix

### Fixed

- the release workflow no longer rewrites the notes of a release that already exists
- a schema upgrade no longer loses its migration, stops with "database disk image is malformed" or corrupts the database when another process (a running server, the cron backup) uses the database meanwhile: the pre-migration fingerprint is read in a separate process, so the upgrading process keeps SQLite's file lock
- documentation: the `false_positive` reward is -2.50 (it was documented as -1.0); the "known learning gaps" list that the code had already closed is replaced; the feature-weight table lists the ranker's actual keys and weights; an unmeasured shadow-mode cost and an unsourced coverage figure are removed; the rollout thresholds are labelled as suggestions
- the paper `report` and `plots` steps read `reward_sensitivity.json`, the file the pipeline writes, and no longer prefer a leftover `reward_sensitivity_results.json` in the output directory (it changed `PAPER_RESULTS_SUMMARY.md` with exit code 0); the 42 published files are unchanged (`tests/test_paper_report_inputs.py`)
- Registering again or uninstalling works after `codex mcp add <name>` replaced, or `codex mcp remove <name>` removed, the server listed right after the issue-memory block in `config.toml`: the closing marker Codex deleted is put back, but only when that provably leaves every other setting as it was.
- `uninstall.sh` stops, and removes nothing else, when it cannot remove the Codex registration, so Codex is never left pointing at a deleted install. It now runs the registration script with the install's own Python by default.
- When undoing a failed registration, a `config.toml` or `AGENTS.md` that another program wrote in the meantime is no longer overwritten or deleted. It is left as it is, and the message names the kept backup.
- `--enable-backup` no longer replaces a crontab it could not read, and it saves the previous crontab in the state directory before changing it.
- `--enable-backup` refuses install or state paths that contain characters the cron shell would act on (`$`, backtick, quotes, `\`, `;`, `&`, `|`, `<`, `>`, `%`, line breaks), instead of writing a cron line that could run part of the path.
- Without a TOML parser (Python 3.10 without `tomli`), registering and removing now stop with nothing changed, instead of editing `config.toml` unchecked.
- Settings under the issue-memory server are recognised in any TOML spelling (quoted keys, arrays of tables), so they are never left behind as a broken partial server. Another server whose name only looks similar is moved out of the block and kept.
- A directory the installer cannot list is treated as not empty, so the installer no longer adopts it or overwrites what it holds.
- A line you add inside the issue-memory block of `AGENTS.md` now stops registration and removal instead of being deleted.
- `--remove` no longer leaves the block's closing comments behind when another server's table sat after them.
- after an install made by 0.1.0, `uninstall.sh` explains that the install root has no marker because older installs did not write one and shows how to remove it, and the no-TOML-parser message names the fix (`PYTHON_BIN=/path/to/python3.11 bash uninstall.sh`)

### Security

- every MCP tool argument is redacted before the query profile, fingerprints, tags, repo name and preference conditions are derived, so no secret reaches storage, and the logged query is redacted too. Covered: secret-named keys in any case or quoting, an `Authorization` scheme and its credential, PGP and truncated private keys, URL passwords (also behind a token user, or with a raw `@` or `/`), tokens and API keys in every field; placeholders, prose words, type names and identifiers stay unchanged, and `env_json` stays valid JSON. Rows stored earlier are not rewritten
- a JSON value under a non-secret key is kept only when it reads as an identifier (words of at most 22 letters, those over 16 letters without a run of five consonants, and digit runs of at most 8), so a long random lowercase token is redacted; upper-case or `SHA1`/`sha256` hex revisions are kept unless a word of the key names a secret (`WEBHOOK_SECRET_SHA256`, `HMAC_KEY_SHA256`)
- redaction also removes a URL password behind a vendor-token user, the credential after an auth scheme word (`{Authorization=Bearer X}`, `api_token=Basic X`), values after `:=`, `?=` and `+=`, YAML block scalars under a secret name, and secret JSON keys in `env_json`, so they no longer reach env fingerprints or variant keys
- `SECURITY.md` and `docs/THREAT_MODEL.md` state exactly what is and is not redacted

## 0.2.0 (2026-04-10, never tagged)

This version was prepared in the repository but never tagged or published as a
release; its changes ship with the next release. The date is the git commit date.

### Added

- **Phase 1.1 — Family-specific thresholds**: `run_feedback_driven_calibration()` in `benchmarks/calibration.py` computes per-family accept/weak thresholds from real feedback data using grid search; `calibrate-thresholds --from-feedback` CLI flag; results include global and per-family optimal thresholds
- **Phase 1.2 — Contextual half-life**: `velocity_multiplier` parameter in `decay_beta_parameters()` and `build_beta_posterior()` adjusts effective half-life based on repo feedback velocity; `query_repo_feedback_velocity()` in storage computes feedback count / baseline_rate (clamped 0.5–3.0); strategy bandit passes velocity through all posterior computations
- **Phase 1.3 — Family-specific ranking weights**: `HeuristicRanker` loads `weight_overrides` from `calibration_profile.json` at initialization; `_weights_for_family()` merges default weights with per-family overrides; `score()` accepts `error_family` parameter; `rank()` extracts error_family from QueryProfile
- **Phase 1.4 — Asymmetric FP cost**: `false_positive` reward changed from −1.0 to −2.5; `FP_SAFETY_BLOCK_THRESHOLD=2` constant in `safe_override.py`; `_candidate_fp_count()` method and FP safety gate in `SafeOverridePolicy.choose()`; `fp_count` field on `StrategyBanditOutcome`
- `tests/test_phase1_improvements.py`: tests covering all Phase 1 items (FP cost, half-life, calibration, weights, bandit, CLI)
- **Phase 0.1 — Feedback loop closure**: weak feedback types (`candidate_accepted`, `candidate_rejected`, `merge_confirmed`, `merge_rejected`, `split_confirmed`, `split_rejected`) now update variant statistics with fractional weights (0.25–0.40)
- **Phase 0.2 — `proven_score` feature**: new Laplace-smoothed ranking feature `(success+1)/(used+2)` with weight 0.08; `support_score` weight raised from 0.02 to 0.05; "proven-variant" reason tag
- **Phase 0.3 — Feature-outcome log**: new `feature_outcome_log` table (migration 010), `log_feature_outcomes()` / `query_feature_outcome_stats()` storage methods, automatic feature-outcome logging in feedback pipeline, `analyze-feature-importance` CLI command
- `tests/test_phase0_improvements.py`: 15 tests covering all Phase 0 items
- `docs/ROADMAP.md`: comprehensive development plan with 5 phases and 22 improvement items
- learning pipeline internals section in `docs/ARCHITECTURE.md` covering posterior model, strategy bandit flow, 23 ranking features, and dense retrieval
- known learning gaps section in `docs/ARCHITECTURE.md` documenting 6 key limitations
- ROADMAP link in `docs/README.md` reading order and start-here list
- calibration profile explanation in `docs/CONFIGURATION.md`
- `session_id` usage guidance and dense retrieval explanation in `docs/USAGE.md`
- owner-key troubleshooting entry in `docs/OPERATIONS.md`
- `docs/ROLLOUT.md` pre-promotion readiness checklist and monitoring additions
- feedback workflow section and scope discipline guidance in `skills/issue-memory-self-learning/SKILL.md`
- concurrent safety test suite (`tests/test_concurrent_safety.py`, 11 tests)

### Changed

- `docs/README.md`: restructured reading order, added owner-key step (#3), moved orchestration checklist to additional references
- `docs/ARCHITECTURE.md`: expanded from module map to include full learning pipeline documentation
- `docs/USAGE.md`: improved `session_id` documentation and dense retrieval visibility
- `docs/OPERATIONS.md`: added owner-key troubleshooting scenario
- `docs/CONFIGURATION.md`: added calibration profile usage explanation
- `docs/ROLLOUT.md`: added transition readiness checklist and dashboard monitoring guidance
- `docs/DEVELOPMENT.md`: added roadmap and learning pipeline to contributor path
- `skills/issue-memory-self-learning/SKILL.md`: major overhaul — added feedback workflow, scope discipline, session_id guidance, and guardrail/preference workflow
- root `README.md`: updated test count (132), added roadmap doc reference
- `RELEASE_NOTES.md`: v0.2.0 release notes

### Fixed

- streaming SHA256 hash in backup verification (P0 — memory safety)
- lifecycle handle cleanup via try/finally guards and join timeout (P0 — resource leak)
- fingerprint digest length 16→32 (P1 — collision reduction)
- corrupt dense blob warning log instead of silent skip (P2)
- JSON decode error warning log instead of silent failure (P2)
- score quantization in ranker to prevent float noise leaking into decisions (P3)

### Removed

- dead code: `sanitize_mapping()` from security module
- dead code: `update_pattern()`, `search_patterns()`, `record_feedback()`, `apply_feedback_update()` from storage
- dead code: unused `decision_policy` attribute from matching
- dead code: unused `enforce_single_mcp_instance` field from settings

## 0.1.0 (2026-03-29)

### Added

- dedicated documentation set under `docs/`
- installation, configuration, usage, operations, architecture, and development guides
- explicit compatibility and dependency documentation
- public-facing community files for contributing, support, and security reporting
- repository-tracked `RELEASE_NOTES.md` for versioned GitHub release text
- GitHub Actions release workflow for publishing the current version and release notes on push to `main`
- release-critical documentation for conversation-owner lifecycle and stdio reuse (`OWNER_KEY_CONTRACT.md`, `ORCHESTRATION_STDIO_REUSE_CHECKLIST.md`)
- documentation coverage for maintenance CLI operations including status payloads, benchmark suites, review queue workflows, and doctor/recommended-config checks
- full maintenance-command surface documentation (26 subcommands), including schema/bootstrap, backups, health diagnostics, review, runtime snapshots, and calibration/benchmark workflows
- lifecycle/operator docs for process slots and owner-key metadata (`running`, `active_count`, `active_slots`, `assigned_slot`, `status_path`, `lock_path`, `owner_key`, `owner_role`, `owner_key_env`)
- explicit owner-key and preference/guardrail documentation updates for `issue_set_preference`, `issue_list_preferences`, `issue_guardrails`, and review-resolve paths (`issue_review_queue`, `issue_review_resolve`)

### Changed

- installer and cron helper guidance now document safer shell-script invocation patterns
- public-facing docs now state Linux and WSL support more explicitly
- package metadata now includes public-facing keywords and classifiers
- removed the retired online/contextual learning runtime paths and their public configuration surface
- aligned docs for current owner-key resolution chain: explicit envs, aliases, `CODEX_THREAD_ID` lineage, parent-process lineage, recent-session inference, and synthetic fallback
- aligned docs for duplication/reuse behavior with explicit exit code `75` handling and lifecycle status visibility
- aligned docs for owner-role inference (`main`, `subagent`, `anonymous`) and repo-side reuse verification (`e2e-mcp-reuse-harness`)
- refreshed rollout/operations/installation documentation to reflect current orchestration posture and review/benchmark tooling
- generalized bundled-skill guidance so the repo no longer carries maintainer-specific plugin paths
- added upgrade coverage for the cleanup migration that drops retired learning-state tables from older installs

### Removed

- retired online/contextual learning runtime paths from active code path
