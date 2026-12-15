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
2. **Sanitization and redaction.** Secrets in the recognised formats listed
   under [Secret leakage](#1-secret-leakage) are removed from every
   caller-supplied string argument that is stored, and from every column of the
   logged query, before the query profile is built and before anything reaches
   the database (`src/codex_issue_memory/security.py`, applied in `app.py`,
   `services/record_service.py`, `services/preference_service.py` and
   `storage.py`). A secret in any other format is stored as given.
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
  - **Vendor token prefixes:** `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`,
    `github_pat_`, `glpat-`, `sk-`, `sk_live_`/`sk_test_`, `AKIA`/`ASIA`, `xox?-`,
    `AIza`, `hf_`, and JWTs. Exception: an `sk-` run of lowercase letters and
    hyphens that is a whole path segment (between two `/` or `\`, as in `/srv/models/sk-classifier-production-weights/`) is kept.
  - **Private-key blocks:** `-----BEGIN ... PRIVATE KEY-----` (PEM, OpenSSH, PGP
    `PRIVATE KEY BLOCK`) up to the END line, or to the end of the text when the
    END line is missing.
  - **URL userinfo:** in `scheme://user:password@host` the password, up to the
    last `@` of the URL, so a raw `@` or `/` in it is covered, also when the
    user part is itself a vendor token (`s3n://AKIA…:password@bucket`); in
    `scheme://token@host` the token. Kept: a plain user name with no password
    (lowercase, at most 20 characters and 3 digits, as in `ssh://git@host`), an
    `@` after a `/`, `?` or `#` in the user part (a path or query, as in
    `https://registry.npmjs.org/@scope/pkg`), and `host:port/...@...`.
  - **Secret-named keys** followed by `=`, `:`, `:=`, `?=` or `+=` (not `==`,
    `=>` or `::`), in any case, with the name bare or quoted (`DB_PASSWORD=`, `db_password:`,
    `"password":`, `'api_key':`, `\"token\":`). A name is secret when its last
    `_`/`-` word is SECRET, TOKEN, PASSWORD, PASSWD, CREDENTIAL(S) or AUTHORIZATION,
    or PWD after a prefix (`MYSQL_PWD`; a bare `PWD` is the working directory), or
    when it ends in PASSWORD, PASSWD, SECRET, TOKEN or APIKEY (`PGPASSWORD`,
    `clientSecret`, `accessToken`). Every `*_KEY` is redacted unless its full name
    is on an allowlist of identifiers (`PRIMARY_KEY`, `CACHE_KEY`, `SORT_KEY`,
    ...), and even then when the value is 24 or more base64-like characters of
    at least two character classes that is not a path (`/`, `./`, `~`). A bare
    `token` (not `TOKEN`) needs a value of 12 or more characters with a digit.
    The whole value is redacted: a quoted value up to its closing quote (to the
    end of the line if there is none), an unquoted value up to whitespace or a
    quote, so a `,` or `;` inside it does not stop it. An unquoted value that is
    an auth scheme word (`Bearer`, `Basic`, `token`, ...; see `_AUTH_SCHEMES`) is
    redacted with the credential after it on the same line (`api_token=Basic X`,
    `ACCESS_TOKEN: Bearer X`). A YAML block scalar indicator (`|`, `>`, `|-`,
    `>-`, ...) at the end of the line is redacted with the more-indented lines
    that follow it (`db_password: |` and its indented lines), whatever they
    hold: the bare-`token` and `*_KEY` allowlist exceptions do not apply to a
    block. An `Authorization`
    value loses its scheme and credential together (`Authorization: [REDACTED]`,
    also after `=`: `{Authorization=Bearer X}`, `HTTP_AUTHORIZATION=Basic X`); a
    `Digest` value is redacted to the end of the line.
  - **`Bearer <credential>`** anywhere.
- **Not treated as a secret (left unchanged).** A value that is a SQL or format
  placeholder (`?`, `:name`, `%s`, `%(name)s`, `$1`), `None`, `null`, `nil`,
  `undefined`, `true`, `false`, or `[REDACTED...]`; after `name:` (both unquoted)
  or after `bearer`, one word from a fixed list of prose words (`too`,
  `missing`, `invalid`, `required`, `token`, `failed`, ...; see `_PROSE_WORDS`),
  so `invalid password: too short` and `missing bearer token` stay readable;
  the list also holds the type names `str`, `bytes`, `string`, `SecretStr`,
  `Any` and `Optional[str]`, so `def f(db_password: str)` stays readable.
- **JSON (`env_json`)** goes through `sanitize_json_text`, which keeps it valid
  JSON. A value is redacted when its key is secret-named by the rule above (or by
  the older key rule: `pass`, `secret`, `token`, `api_key`, `authorization`,
  `credential`, `private_key` as a word of the key), when free-text redaction
  changes it, or when the whole value is a vendor token or 24 or more
  `[A-Za-z0-9_-]` characters. Kept: a readable identifier (lowercase words of
  at most 22 letters or runs of at most 8 digits, joined by `_`, `-` or `.`,
  where a word longer than 16 letters has no run of five consonants, such as
  `research_environment_2024` or `internationalization_enabled`) and a hex
  revision of 7 to 64 characters, in either case, under a key with a COMMIT,
  SHA (or SHA followed by digits: `SHA1`, `sha256`), REV or REVISION word
  (`GIT_COMMIT`, `GIT_SHA1`) and no word that names a secret (`SECRET`,
  `TOKEN`, `PASSWORD`, `KEY`, `HMAC`, `SIGNING`, `SIGNATURE`, `PRIVATE`, ...). A **key** that is itself a secret is
  replaced by `[REDACTED]` (`[REDACTED_2]`, `[REDACTED_3]`, ... when several
  collide, numbered in the order of their values so the input order does not
  matter): a key that free-text redaction would change (a vendor token,
  `DB_PASSWORD=X`, a URL password), or a key that the whole-value rule above
  would redact (a vendor token, or 24 or more `[A-Za-z0-9_-]` characters that
  are not a readable identifier) and that is not an environment variable name
  in `UPPER_SNAKE_CASE` (`TF_FORCE_GPU_ALLOW_GROWTH` is kept). The value under such a key is
  still judged by the original key. The stored `env_json`, the env
  fingerprint (its label included) and the variant key are built from the
  redacted JSON, so a secret key reaches none of them.
- **Where it runs.** On every caller-supplied string argument of every MCP
  tool, in `app.py` (and again in `RecordService.record` and
  `PreferenceService.set_rule` for callers that use the services directly),
  before anything is derived from it. So the stored tags, repository name,
  entity slots, fingerprints, variant keys, preference conditions and every
  column of `retrieval_events` are built from redacted text, and a read-only
  lookup (`issue_list_preferences`, `issue_guardrails`, `issue_recent`) uses the
  same redacted key as the stored row. `storage.py` redacts the logged query
  fields and notes once more. Arguments with a fixed vocabulary
  (`feedback_type`, `actor`, `mode`, `decision`) are redacted and then rejected
  unless they are a known value.
- **Tests.** `tests/test_memory_security.py`:
  `test_sanitize_text_redacts_inline_secrets`, `test_extra_secret_formats_are_redacted`,
  `test_authorization_scheme_is_redacted_with_the_credential`,
  `test_truncated_key_block_is_redacted_to_the_end_of_the_text`,
  `test_sanitize_text_leaves_ordinary_error_text_unchanged` and
  `test_newer_rule_ordinary_text_is_unchanged` (false-positive corpus, including the
  thresholds of the allowlisted `*_KEY` rule),
  `test_json_keys_use_the_free_text_name_rule`,
  `test_json_identifiers_are_kept_and_opaque_values_are_not`,
  `test_secrets_are_redacted_in_every_stored_field_and_logged_query`;
  `tests/test_redaction_every_field.py` seeds every caller-supplied string of
  every MCP tool with each of 25 secret formats and reads every cell of every
  table (FTS tables included) and the raw bytes of every file under the store
  root, and also pins that a non-secret `env_json` keeps its fingerprint, that
  the vocabulary arguments reject a seeded value and that a lookup by a
  secret-bearing `repo_name` still finds the redacted stored rule;
  `tests/test_redaction_formats.py` (a vendor-token URL user, a scheme word
  after a secret name, `:=`/`?=`/`+=`, YAML block scalars, secret JSON keys in
  the stored `env_json`, env fingerprint and variant key, and the JSON values
  that are kept); `tests/test_ops.py` (`env_json`, verification output, notes).
- **Residual.**
  - Rows written before this redaction existed, or before a format was added,
    are not rewritten. No maintenance command rewrites stored rows. To find
    affected rows, query a copy of the database read-only, for example
    `sqlite3 "file:/path/to/issue_memory.sqlite3?mode=ro" "SELECT id FROM issue_episodes WHERE raw_error LIKE '%ghp_%'"`;
    to be rid of them, delete the affected patterns from a copy you control or
    start a new database (`ISSUE_MEMORY_DB_PATH`), and remember that older
    backups still hold them.
  - Not detected: a secret with no recognisable prefix, key name or URL position
    (for example a random password written as plain prose); a value after a
    name not covered above (`MYSQL_PASS=`, `pass=`, `api_secret_value=`); a flag form with no `=` (`--password X`, `curl -u user:pass`);
    a cookie (`Cookie:`, `Set-Cookie:`); a password whose first characters are
    digits followed by `/` in a URL (read as a port); a plain lowercase user name
    used as a token in a URL.
  - Not detected, by name or separator shape: a plural name (`SECRETS=`,
    `API_TOKENS=`, `PASSWORDS=`, `{"secrets": {...}}`, `{"api_tokens": [...]}`;
    the word list has CREDENTIALS but not SECRETS, TOKENS or PASSWORDS); `=>`
    after a name (`'password' => 'X'`); a bare `Pwd=`; a dotted JSON key
    (`{"password.value": "X"}`); a doubly escaped JSON key
    (`{\\\"password\\\": ...}`); a quoted credential after `Bearer`
    (`Bearer "X"`); a credential on the line after `Authorization: Bearer`.
  - Not detected, with invisible or look-alike characters: a zero-width
    character (U+200B) inside a secret name, between the name and its
    separator, or inside a vendor token; a full-width separator (`＝`); a letter
    or digit glued in front of a vendor token (`xghp_...`).
  - Not detected in a JSON value under a neutral key: a value with `.`, `/`,
    `+` or `=` in it is never opaque, so these are kept: `ya29.` OAuth tokens,
    AWS-secret-shaped base64 with `/`, base64 with `+` or `=`, a two-part
    JWT-like value, the dotted twin of a redacted token
    (`tkn.123456789012.zxcvbnmasdfghjklqw`, while `tkn-123456789012-...` is
    redacted), and `abcdefghijklmnopqrstuvwx.qwert` (the same value with `-` is
    redacted). A lowercase value of letter words (at most 22 letters each,
    those over 16 letters without a run of five consonants) or digit runs (at
    most 8) joined by `_`, `-` or `.` is kept as a readable identifier at any
    length, even when it is a token.
  - Over-redaction is possible: an unquoted value runs to the next whitespace,
    and an unknown word after `Authorization:` is redacted with the word after it;
    a YAML block after a secret name is redacted down to its last more-indented
    line. A value after a secret name is redacted even when it is a name or a
    reference rather than a secret: Hugging Face special-token settings
    (`tokenizer.pad_token = tokenizer.eos_token`, `{'pad_token': '[PAD]'}`,
    `unk_token=<unk>`), code that reads a secret
    (`api_key = os.getenv('OPENAI_API_KEY')`, `password = getpass.getpass()`)
    and template references (`${{ secrets.GITHUB_TOKEN }}`, `${DB_PASSWORD}`,
    `$DB_PASSWORD`, `$(cat ~/.hf_token)`). In JSON, a UUID under any key is
    redacted (`{"RUN_ID": "123e4567-e89b-12d3-a456-426614174000"}`; the same UUID
    in free text is kept), and so is any other value of 24 or more
    `[A-Za-z0-9_-]` characters that is not a lowercase identifier, such as a
    CamelCase name (`CosineAnnealingWarmRestarts`, `TrainResNet50Baseline_v2`)
    or a capitalised identifier (`Research_Environment_2024`). UUIDs are not
    exempted because many API keys are UUIDs. A JSON key of that shape that is
    not an `UPPER_SNAKE_CASE` name (a long camelCase key, a commit hash used as
    a key) is replaced by `[REDACTED]`. On a corpus of 63 lines of ordinary
    error output and code and 24 environment values (no secret in any of them),
    12 lines and 4 values are changed, each by one of these rules.
  - `ISSUE_MEMORY_ENABLE_REDACTION=0` turns redaction off.
  - The arguments are held unredacted in process memory until the tool
    redacts them at entry. Code that builds a query profile itself and calls
    `IssueMatcher` or `storage.log_retrieval_event` directly (not through an MCP
    tool) bypasses this entry redaction; `storage.py` then redacts only the
    query text, normalized query, command and path columns.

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
  The label is defined for text values: a value counts as reported when it has a
  character other than space, `\t`, `\n`, `\v`, `\f` and `\r` (Unicode spaces
  count as content), and the Python rule and the SQL rule agree on this set. A
  BLOB written by direct SQL is outside the definition; no MCP tool writes one.
- **Tests.** `tests/test_evidence_label.py`:
  `test_evidence_level_from_stored_fields`,
  `test_four_records_show_their_level_in_record_match_and_get`,
  `test_variant_takes_its_strongest_episode_and_raw_sql_rows_are_labelled`,
  `test_search_results_carry_the_label`,
  `test_blank_set_is_the_six_ascii_whitespace_characters`,
  `test_python_and_sql_rules_agree_on_every_blank_grid_pair`.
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
