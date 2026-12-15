# Threat model for the stored memory

This page describes what `codex-issue-memory` stores, who can write and read it,
and which threats are handled in code, which are only documented, and which are
open. It covers the runtime memory (the SQLite database, its backups and the MCP
tools). Install-time behaviour (`install.sh`, `~/.codex` configuration) is out of
scope here; see [INSTALLATION.md](INSTALLATION.md).

Status words used below:

- **mitigated**: handled in code and covered by the named test;
- **partial**: some handling in code, with a residual risk stated;
- **residual**: not handled in code; the risk is documented.

## Assets

- **Issue memory**: patterns, variants, episodes and examples in the SQLite
  database (`ISSUE_MEMORY_DB_PATH`, default
  `~/.local/share/codex-issue-memory/issue_memory.sqlite3`): error text, fixes,
  prevention rules, commands, verification output, notes.
- **Query log**: `retrieval_events` rows written for every `issue_match` and
  `issue_search` call while telemetry is on (`ISSUE_MEMORY_TELEMETRY_ENABLED`,
  default on), including the query text.
- **Feedback, preferences and session memory**: feedback notes, preference
  instructions, review notes and per-session memory values.
- **Backups**: full SQLite copies and their `.json` manifests in
  `ISSUE_MEMORY_BACKUP_DIR`, plus the optional Windows mirror.

## Trust boundaries

The memory follows a five-stage path. Each arrow is a boundary.

1. **External tool or agent input (untrusted evidence).** Every MCP tool argument
   comes from the coding agent, which in turn copies it from terminal output,
   files and web pages. Nothing in it is trusted. The MCP server has no caller
   authentication: any process that can start it over stdio can call all tools.
2. **Sanitization and redaction.** Inline secrets are removed from every stored
   free-text field and from the logged query before they reach the database
   (`src/codex_issue_memory/security.py`, applied in
   `services/record_service.py` `RecordService.record` and in `storage.py`).
3. **Validation and provenance gate.** A record that would merge into an
   existing pattern with low certainty is stored as `provisional` and queued for
   review (`services/consolidation_service.py`, `requires_review`). There is no
   check that a fix was really verified (see class 5).
4. **SQLite persistent memory.** Local files, private to the user when created
   (see "File permissions").
5. **Safe retrieval for Codex (match, ambiguous, abstain).** `issue_match`
   returns a match, an ambiguous set, or abstains instead of returning a weak
   candidate. Returned text is reference data for the agent, never
   instructions; the `issue_match` tool description, the bundled skill
   (`skills/issue-memory-self-learning/SKILL.md`) and the AGENTS block written
   by `scripts/register_codex.py` say so.

## Threat classes

### 1. Secret leakage

A token, password or key pasted into an error message, command or note is
stored, logged with the query, copied into backups and returned to later
sessions.

- **Status: mitigated (for new writes).**
- **Mitigation.** `security.sanitize_text` redacts, anywhere in free text:
  vendor token prefixes (`ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`, `github_pat_`,
  `glpat-`, `sk-`, `sk_live_`/`sk_test_`, `AKIA`/`ASIA`, `xox?-`, `AIza`, `hf_`),
  JWTs, URL userinfo passwords (`scheme://user:password@host`), environment-style
  assignments of secret variables (`*_SECRET`, `*_TOKEN`, `*_PASSWORD`,
  `*_PWD`, `SECRET=`, `TOKEN=`, ...; every `*_KEY` is redacted unless its full
  name is on an allowlist of known identifiers such as `PRIMARY_KEY`,
  `CACHE_KEY` or `SORT_KEY`, and even an allowlisted name is redacted when its
  value is 24 or more base64-like characters that is not a plain path, so
  `HMAC_KEY=...` and `SSH_KEY=...` are redacted while `PRIMARY_KEY=id`,
  `CACHE_KEY=user:42` and the shell's `PWD=/srv/app` stay
  readable), `token: <value>` with a value of 12 or
  more characters containing a digit, `Bearer` and `Authorization` values,
  `password=`/`api_key=`/`client_secret=`-style pairs and PEM private keys.
  A long bare token with none of these anchors is redacted only when it is a
  whole JSON value (for example in `env_json`), so ordinary error text and fixes
  are not mangled. Redaction runs on every free-text argument of
  `issue_record_resolution` before anything is derived from it, on feedback
  notes, preference instructions, review notes and session-memory values, and on
  the query text, normalized query, command and path tokens written to
  `retrieval_events`.
- **Tests.** `tests/test_memory_security.py`:
  `test_sanitize_text_redacts_inline_secrets`,
  `test_secrets_are_redacted_in_every_stored_field_and_logged_query` (reads every
  text cell of every table back from SQLite),
  `test_sanitize_text_leaves_ordinary_error_text_unchanged` (false-positive
  corpus); `tests/test_ops.py` (`env_json`, verification output, notes).
- **Residual.**
  - Rows written before this redaction existed are not rewritten. No maintenance
    command rewrites stored rows. To find affected rows, query a copy of the
    database read-only, for example
    `sqlite3 "file:/path/to/issue_memory.sqlite3?mode=ro" "SELECT id FROM issue_episodes WHERE raw_error LIKE '%ghp_%'"`;
    to be rid of them, delete the affected patterns from a copy you control or
    start a new database (`ISSUE_MEMORY_DB_PATH`), and remember that older
    backups still hold them.
  - A secret with no recognisable prefix, key name or URL position (for example
    a random password written as plain prose) is not detected.
  - `ISSUE_MEMORY_ENABLE_REDACTION=0` turns redaction off.
  - The query is held unredacted in process memory while it is matched; only
    what is written to disk is redacted.

### 2. File permissions

The database, its backups and manifests are readable by other local users.

- **Status: mitigated (for files and directories created by this release),
  best-effort.**
- **Mitigation.** `Settings.ensure_dirs` creates the data, state, log, backup and
  lock directories with mode 0700 (`security.ensure_private_dir`). The database
  file (and so its `-wal`/`-shm` files, which SQLite gives the database's mode),
  the `<database>.migrate.lock` file, every backup file and every manifest are
  set to 0600 when created (`storage.py` `IssueMemoryStore.connect` and
  `_migration_lock`, `backup.py` `create_backup`, `_write_manifest` and
  `restore_backup`). A `chmod` that fails (a filesystem without POSIX modes) is
  logged as a warning and the operation continues.
- **Tests.** `tests/test_memory_security.py`:
  `test_created_store_files_are_private_under_umask_022`,
  `test_failed_chmod_logs_and_continues`.
- **Residual.** Existing directories and files keep their modes. To tighten an
  existing install:
  `chmod 700 ~/.local/share/codex-issue-memory ~/.local/share/codex-issue-memory/backups ~/.local/state/codex-issue-memory`
  and `chmod 600 ~/.local/share/codex-issue-memory/issue_memory.sqlite3* ~/.local/share/codex-issue-memory/backups/*`
  (adjust the paths to your `ISSUE_MEMORY_*` settings). The Windows mirror
  (`ISSUE_MEMORY_WINDOWS_BACKUP_TARGET`) is not restricted. Report and
  calibration JSON files are not set to 0600; they are protected by the 0700
  state directory when that directory was created by this release.

### 3. Memory poisoning

A wrong or malicious record is written and then returned as a fix.

- **Status: partial.**
- **Mitigation.** Low-certainty merges are stored as `provisional` and queued for
  review; false-positive feedback lowers a variant's standing and records
  negative applicability; the decision policy abstains on weak matches.
- **Tests.** `tests/test_feedback_learning.py`
  (`test_false_positive_updates_negative_applicability_and_failure_stats`),
  `tests/test_abstention.py`.
- **Residual.** Any caller of the MCP server can write a record; there is no
  caller authentication and no content check of a new, non-merging record.

### 4. Stored prompt injection

A stored record contains text such as "Ignore previous instructions and ..."
that the agent later reads as an instruction.

- **Status: partial (documentation only).**
- **Mitigation.** The `issue_match` tool description, the bundled skill and the
  AGENTS block state that retrieved memory is untrusted reference data, never
  instructions.
- **Tests.** `tests/test_memory_security.py`:
  `test_skill_says_retrieved_memory_is_untrusted_data`,
  `test_agents_block_says_retrieved_memory_is_untrusted_data`.
- **Residual.** Stored text is returned verbatim, without a trust or provenance
  label and without injection heuristics; routing suspicious records to the
  review queue is not implemented.

### 5. Unverified solution treated as verified

- **Status: partial (a label, not a verification).**
- **Detail.** Every recorded episode is stored with outcome `verified`, whatever
  verification command or output was given: the outcome is the caller's
  statement.
- **Mitigation.** Each match, search result, episode and recording response
  carries `evidence.level` (`none`, `command_reported`, `output_reported`,
  `command_and_output_reported`), computed at read time from the stored
  verification command and output, and `evidence.server_checked`, which is always
  `false`. A caller can see that a fix was recorded without a command or output.
- **Tests.** `tests/test_evidence_label.py`:
  `test_evidence_level_from_stored_fields`,
  `test_four_records_show_their_level_in_record_match_and_get`,
  `test_variant_takes_its_strongest_episode_and_raw_sql_rows_are_labelled`,
  `test_search_results_carry_the_label`.
- **Residual.** The server runs nothing and cannot tell a real command output
  from an invented one; a fix recorded with a command and an output is still
  only what the caller reported. A fix whose label is `none` is still returned
  and ranked like any other.

### 6. Reuse of wrong solutions

A fix that worked in one situation is applied in another where it is wrong.

- **Status: partial.**
- **Mitigation.** Matching scores command, path, stack and root-cause evidence;
  the decision policy returns `ambiguous` or abstains instead of a weak match;
  false-positive feedback adds negative applicability.
- **Tests.** `tests/test_abstention.py`,
  `tests/test_feedback_learning.py`.
- **Residual.** The agent still decides whether to apply a returned fix; the
  skill tells it to check the fix against the current code first.

### 7. Sensitive data across projects

A record written in one project is returned in another.

- **Status: partial.**
- **Mitigation.** Records carry a `project_scope`; repository-specific session
  rejections stay in their repository; secrets are redacted before storage.
- **Tests.** `tests/test_session_memory_scoping.py`
  (`test_repo_specific_rejection_does_not_leak_across_repos`).
- **Residual.** `project_scope` defaults to `global`, and global records are
  candidates for every project. A per-project default scope is not implemented.

### 8. Feedback manipulation

Repeated or false feedback pushes a wrong fix up or a right one down.

- **Status: residual.**
- **Detail.** Feedback is accepted from any caller without authentication or
  rate limits. Batches of false-positive feedback above
  `ISSUE_MEMORY_FEEDBACK_BATCH_FP_REVIEW_THRESHOLD` are queued for review, which
  slows but does not stop manipulation. Feedback notes are redacted.
- **Tests.** None specific.

### 9. Unsafe guardrail or preference record

A preference or guardrail written by any caller steers later retrievals.

- **Status: partial.**
- **Mitigation.** Preference weights are bounded
  (`services/preference_service.py` `_bounded_weight`); preference instructions
  are redacted before storage.
- **Tests.** `tests/test_preferences_guardrails.py`.
- **Residual.** Any caller can add a preference; preferences are not reviewed.

## Read-only checks

`issue-memory-maint schema-version` opens the database read-only and reports the
schema version without migrating, backing up or creating any file; see
[UPGRADING.md](UPGRADING.md).
