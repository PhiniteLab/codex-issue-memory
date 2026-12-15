# Releasing

## One version authority

The version lives in one place: `[project].version` in `pyproject.toml`.

- `codex_issue_memory.__version__` and `agent_eval.__version__` derive from it
  (installed package metadata; a plain source tree reads `pyproject.toml`).
- `.codex-plugin/plugin.json` and `CITATION.cff` carry a `version` that must equal it.
- `tests/test_version_consistency.py` fails when any of them differs, when a second
  `__version__` literal appears, when `CHANGELOG.md` or `RELEASE_NOTES.md` is not
  newest-first and dated, or when either names a version newer than `pyproject.toml`
  without the words "never tagged".
- Commit subjects (`verX.Y.Z - ...`) are a commit counter and say nothing about the
  package version.

After editing the version, reinstall the editable package (`pip install -e .`);
until then the installed metadata still reports the old number and the consistency
test says so.

## Checks

`.github/workflows/ci.yml` runs on every pull request and push to `main`, and is
reused by the release workflow. Jobs:

| Job | What it runs |
|---|---|
| `lint` (Python 3.10) | `ruff check src tests scripts experiments agent_eval`, `pyright`, `shellcheck install.sh uninstall.sh scripts/*.sh`, `scripts/validate_plugin_distribution.py` |
| `test` (3.10 and 3.12) | migration and upgrade tests, the end-to-end MCP reuse harness script, then the full suite with `make coverage` |
| `package` | `python -m build`, `twine check dist/*`, the wheel carries every `sql/*.sql` file, the wheel installs into a clean environment and `issue-memory-maint --help` runs |
| `audit` | `pip-audit .` over the runtime dependencies; a finding fails the job |

Tool versions are pinned in the `dev` extra of `pyproject.toml`. Most of the lint and
test commands run locally with `make ci` (ShellCheck, build and audit: run them as in `ci.yml`).

**Coverage floor: 80 %** (`COVERAGE_FLOOR` in the `Makefile`). The floor is the
total measured when it was set, rounded down to a multiple of 5. To see the
current total, run `make coverage` (the `test` job of CI prints it too). Raise the
floor when coverage grows; never lower it to make a change pass.

`pip-audit` has no ignore list. If a finding cannot be fixed, add a
`.pip-audit-ignore` file with one vulnerability id per line and the reason in a
comment, and pass each id with `--ignore-vuln`.

## Cutting a release

1. In `CHANGELOG.md` rename `## Unreleased` to `## X.Y.Z (YYYY-MM-DD)` (the commit
   date of the release commit) and write the same section into `RELEASE_NOTES.md` as
   `# Release X.Y.Z (YYYY-MM-DD)` above the earlier releases.
2. Set `version` in `pyproject.toml`, `.codex-plugin/plugin.json` and `CITATION.cff`
   to `X.Y.Z`, then run `pip install -e .` and `make ci`.
3. Commit and push to `main`; wait for `ci` to pass.
4. Tag the commit and push the tag:

   ```bash
   git tag -a vX.Y.Z -m "Release X.Y.Z"
   git push origin vX.Y.Z
   ```

`.github/workflows/release.yml` runs only for a pushed `v*` tag. It runs the CI
workflow for that commit first, then checks that the tag equals the `pyproject.toml`
version and that both `CHANGELOG.md` and `RELEASE_NOTES.md` have a section for it.
It builds and checks the distribution and creates the GitHub release with that
section as its notes and the sdist and wheel attached.

The workflow stops with an error when a release for the tag already exists. A
published release is never rewritten; fix a mistake with a new patch version.
