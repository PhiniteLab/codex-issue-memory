"""``scripts/check_release.py``: the rules a tag must pass before it is released.

The release workflow runs the script for a pushed ``v*`` tag; these tests run it on small
repository trees built here, so the rules hold locally and in CI alike. Each failure case
is a way the earlier inline check let a wrong release through: an old version, a section
that says "never tagged", or the Unreleased preamble in the release body.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_release.py"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"

CHANGELOG_PREAMBLE = (
    "Changes since the last published state of the repository. The version number\n"
    "for this release is set when it is cut (see `docs/RELEASING.md`).\n"
)
NOTES_PREAMBLE = (
    "Changes since the last published state of the repository. The release number is\n"
    "set when the release is cut; see `docs/RELEASING.md`.\n"
)


def _tree(
    tmp_path: Path,
    *,
    version: str = "0.3.0",
    changelog_sections: str | None = None,
    notes_sections: str | None = None,
) -> Path:
    (tmp_path / "pyproject.toml").write_text(f'[project]\nname = "x"\nversion = "{version}"\n', encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text(
        "# Changelog\n\n"
        + (
            changelog_sections
            if changelog_sections is not None
            else f"## {version} (2026-05-01)\n\n### Added\n\n- the new thing\n\n## 0.1.0 (2026-03-29)\n\n- first\n"
        ),
        encoding="utf-8",
    )
    (tmp_path / "RELEASE_NOTES.md").write_text(
        notes_sections
        if notes_sections is not None
        else f"# Release {version} (2026-05-01)\n\nThe new thing.\n\n---\n\n# Release 0.1.0 (2026-03-29)\n\nFirst.\n",
        encoding="utf-8",
    )
    return tmp_path


def _run(root: Path, tag: str, *tags: str, notes_out: Path | None = None) -> subprocess.CompletedProcess[str]:
    argv = [sys.executable, str(SCRIPT), "--tag", tag, "--root", str(root)]
    for existing in tags or ("v0.1.0",):
        argv += ["--existing-tag", existing]
    if notes_out is not None:
        argv += ["--notes-out", str(notes_out)]
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def test_a_matching_first_section_passes_and_writes_only_its_body(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    out = tmp_path / "notes.md"

    proc = _run(root, "v0.3.0", notes_out=out)

    assert proc.returncode == 0, proc.stderr
    assert out.read_text(encoding="utf-8") == "\nThe new thing.\n"
    assert "Releasing v0.3.0" in proc.stdout


def test_the_tag_must_equal_the_pyproject_version(tmp_path: Path) -> None:
    proc = _run(_tree(tmp_path), "v0.3.1")

    assert proc.returncode == 1
    assert "does not match the pyproject.toml version 0.3.0" in proc.stderr


def test_an_older_section_is_never_released(tmp_path: Path) -> None:
    # pyproject and tag say 0.1.0, but the newest numbered section is 0.3.0: the 0.1.0 text
    # further down must not become the release.
    root = _tree(tmp_path, version="0.1.0", changelog_sections="## 0.3.0 (2026-05-01)\n\n- new\n\n## 0.1.0 (2026-03-29)\n\n- first\n")
    (root / "RELEASE_NOTES.md").write_text(
        "# Release 0.3.0 (2026-05-01)\n\nNew.\n\n---\n\n# Release 0.1.0 (2026-03-29)\n\nFirst.\n", encoding="utf-8"
    )

    proc = _run(root, "v0.1.0", "v0.0.1")

    assert proc.returncode == 1
    assert "CHANGELOG.md: the first numbered section is 0.3.0, not 0.1.0" in proc.stderr
    assert "RELEASE_NOTES.md: the first numbered section is 0.3.0, not 0.1.0" in proc.stderr


def test_an_unreleased_heading_above_the_section_is_skipped_not_released(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        changelog_sections=f"## Unreleased\n\n{CHANGELOG_PREAMBLE}\n- later\n\n## 0.3.0 (2026-05-01)\n\n- the new thing\n",
        notes_sections=f"# Unreleased\n\n{NOTES_PREAMBLE}\n---\n\n# Release 0.3.0 (2026-05-01)\n\nThe new thing.\n",
    )
    out = tmp_path / "notes.md"

    proc = _run(root, "v0.3.0", notes_out=out)

    assert proc.returncode == 0, proc.stderr
    assert "preamble" not in out.read_text(encoding="utf-8")


@pytest.mark.parametrize("where", ["changelog", "notes"])
def test_a_section_that_says_never_tagged_is_refused(where: str, tmp_path: Path) -> None:
    root = _tree(tmp_path)
    path = root / ("CHANGELOG.md" if where == "changelog" else "RELEASE_NOTES.md")
    text = path.read_text(encoding="utf-8").replace("2026-05-01)", "2026-05-01, never tagged)\n\nThis was never tagged.", 1)
    path.write_text(text, encoding="utf-8")

    proc = _run(root, "v0.3.0")

    assert proc.returncode == 1
    assert "never tagged" in proc.stderr


@pytest.mark.parametrize(
    "preamble",
    [
        CHANGELOG_PREAMBLE,
        NOTES_PREAMBLE,
        # only the second sentence left, wrapped across a line as in the real files
        "The version number\nfor this release is set when it is cut.\n",
        "The release number is\nset when the release is cut.\n",
    ],
)
def test_the_unreleased_preamble_must_not_reach_the_release_body(preamble: str, tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        changelog_sections=f"## 0.3.0 (2026-05-01)\n\n{preamble}\n- new\n",
        notes_sections=f"# Release 0.3.0 (2026-05-01)\n\n{preamble}\nNew.\n",
    )

    proc = _run(root, "v0.3.0")

    assert proc.returncode == 1
    assert "Unreleased preamble" in proc.stderr


@pytest.mark.parametrize(("existing", "refused"), [(("v0.3.0",), False), (("v0.4.0",), True), (("v0.2.9", "v0.1.0"), False), (("v0.3.1", "v0.1.0"), True)])
def test_a_version_not_above_the_highest_existing_tag_is_refused(
    existing: tuple[str, ...], refused: bool, tmp_path: Path
) -> None:
    # v0.3.0 itself may be among the existing tags (it is the one being pushed); only others count.
    proc = _run(_tree(tmp_path), "v0.3.0", *existing)

    assert (proc.returncode == 1) is refused, proc.stderr
    if refused:
        assert "is not higher than the existing tag" in proc.stderr


def test_a_missing_section_is_refused(tmp_path: Path) -> None:
    root = _tree(tmp_path, changelog_sections="## 0.1.0 (2026-03-29)\n\n- first\n", notes_sections="# Unreleased\n\nx\n")

    proc = _run(root, "v0.3.0")

    assert proc.returncode == 1
    assert "RELEASE_NOTES.md has no numbered section" in proc.stderr


def test_the_workflow_runs_the_script_with_full_tag_history() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "fetch-depth: 0" in text, "the check compares against every existing tag"
    assert 'python scripts/check_release.py --tag "$TAG" --notes-out release-notes.md' in text
