"""One version authority: ``pyproject.toml`` ``[project].version``.

Every other place that states a version either derives from it or is asserted
equal to it here, so a release cannot ship with two different numbers.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib  # pyright: ignore[reportMissingImports]

ROOT = Path(__file__).resolve().parents[1]


def _pyproject_version() -> str:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _as_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def test_pyproject_version_is_a_plain_release_number() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", _pyproject_version())


def test_package_version_derives_from_pyproject() -> None:
    import codex_issue_memory

    assert codex_issue_memory.__version__ == _pyproject_version(), (
        "installed metadata differs from pyproject.toml; reinstall with `pip install -e .`"
    )


def test_agent_eval_version_is_the_package_version() -> None:
    import agent_eval
    import codex_issue_memory

    assert agent_eval.__version__ == codex_issue_memory.__version__


@pytest.mark.parametrize("source", ["src/codex_issue_memory/__init__.py", "agent_eval/__init__.py"])
def test_no_second_version_literal_in_python_sources(source: str) -> None:
    text = (ROOT / source).read_text(encoding="utf-8")
    assert not re.search(r"""^__version__\s*=\s*["']""", text, re.MULTILINE)


def test_plugin_manifest_version_matches_pyproject() -> None:
    plugin = json.loads((ROOT / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert plugin["version"] == _pyproject_version()


def test_citation_version_matches_pyproject() -> None:
    match = re.search(r"^version:\s*(\S+)\s*$", (ROOT / "CITATION.cff").read_text(encoding="utf-8"), re.MULTILINE)
    assert match is not None, "CITATION.cff has no `version:` line"
    assert match.group(1).strip("\"'") == _pyproject_version()


def _headings(path: str, prefix: str, word: str) -> list[tuple[str, str]]:
    """Return ``(version-or-'Unreleased', rest-of-heading)`` for each release heading."""
    pattern = re.compile(rf"^{prefix} (?:{word} )?(Unreleased|\d+\.\d+\.\d+)(.*)$", re.MULTILINE)
    text = (ROOT / path).read_text(encoding="utf-8")
    return [(m.group(1), m.group(2).strip()) for m in pattern.finditer(text)]


@pytest.mark.parametrize(
    ("path", "prefix", "word"),
    [("CHANGELOG.md", "##", ""), ("RELEASE_NOTES.md", "#", "Release")],
)
def test_release_history_is_ordered_and_honest(path: str, prefix: str, word: str) -> None:
    entries = _headings(path, prefix, word)
    assert entries, f"{path} has no release headings"
    current = _as_tuple(_pyproject_version())

    versions = [version for version, _ in entries]
    if "Unreleased" in versions:
        assert versions[0] == "Unreleased"
    numbered = [(_as_tuple(version), rest) for version, rest in entries if version != "Unreleased"]
    assert [v for v, _ in numbered] == sorted((v for v, _ in numbered), reverse=True), "newest first"

    for version, rest in numbered:
        assert re.search(r"\(\d{4}-\d{2}-\d{2}\b", rest), f"{path}: {version} has no date"
        if version > current:
            assert "never tagged" in rest, f"{path}: {version} is newer than pyproject but not marked never tagged"


def test_release_workflow_runs_only_for_version_tags() -> None:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    on_block = text.split("\njobs:", 1)[0]
    assert "tags:" in on_block and "v*" in on_block
    assert "branches:" not in on_block and "paths:" not in on_block
