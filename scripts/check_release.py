#!/usr/bin/env python3
"""Check that a tag may be released, and write the release notes body.

``.github/workflows/release.yml`` runs this for a pushed ``vX.Y.Z`` tag; it also runs
locally before tagging (see ``docs/RELEASING.md``)::

    python scripts/check_release.py --tag v1.2.3

The check fails (exit 1, one reason per line on stderr) unless all of these hold:

* the tag equals ``v`` plus ``[project].version`` in ``pyproject.toml``;
* the tag's version is the FIRST numbered section of ``CHANGELOG.md`` (``## X.Y.Z``) and of
  ``RELEASE_NOTES.md`` (``# Release X.Y.Z``), so an older section is never released;
* that section does not say "never tagged", and its body does not carry the text of the
  ``Unreleased`` preamble ("... is set when the release is cut");
* the version is higher than every other existing ``v*`` tag (``git tag --list 'v*'``,
  or the tags given with ``--existing-tag``).

With ``--notes-out PATH`` the body of the ``RELEASE_NOTES.md`` section is written there.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

try:  # Python 3.11+
    import tomllib  # pyright: ignore[reportMissingImports]
except ImportError:  # pragma: no cover - Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]  # pyright: ignore[reportMissingImports]

NEVER_TAGGED = re.compile(r"never tagged", re.IGNORECASE)
# The two spellings of the Unreleased preamble in CHANGELOG.md and RELEASE_NOTES.md.
UNRELEASED_PREAMBLE = re.compile(r"is\s+set\s+when\s+(?:the\s+release|it)\s+is\s+cut|Changes\s+since\s+the\s+last\s+published\s+state")
VERSION = re.compile(r"\d+\.\d+\.\d+")


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _sections(text: str, heading: str) -> list[tuple[str, str]]:
    """``(version, body)`` for each numbered section, in file order.

    ``heading`` is the heading prefix (``"## "`` or ``"# Release "``). A body runs to the next
    heading of the same level; a trailing ``---`` separator is dropped.
    """
    level = heading.split(" ", 1)[0]
    starts = list(re.finditer(rf"^{re.escape(heading)}(\d+(?:\.\d+)*)\b[^\n]*\n", text, re.MULTILINE))
    sections: list[tuple[str, str]] = []
    for match in starts:
        rest = text[match.end() :]
        end = re.search(rf"^{re.escape(level)} ", rest, re.MULTILINE)
        body = rest[: end.start()] if end else rest
        sections.append((match.group(1), re.sub(r"\n---\s*\Z", "", body.rstrip()).rstrip() + "\n"))
    return sections


def _check_section(name: str, sections: list[tuple[str, str]], version: str, problems: list[str]) -> str | None:
    if not sections:
        problems.append(f"{name} has no numbered section")
        return None
    first_version, first_body = sections[0]
    if first_version != version:
        problems.append(
            f"{name}: the first numbered section is {first_version}, not {version}; "
            "the section for the release must come first"
        )
        return None
    if NEVER_TAGGED.search(first_body):
        problems.append(f"{name}: the {version} section says it was never tagged")
    if UNRELEASED_PREAMBLE.search(first_body):
        problems.append(f"{name}: the {version} section still carries the text of the Unreleased preamble")
    return first_body


def existing_release_tags(repo: Path) -> list[str]:
    out = subprocess.run(
        ["git", "tag", "--list", "v*"], cwd=repo, capture_output=True, text=True, check=False
    )
    return out.stdout.split() if out.returncode == 0 else []


def check_release(root: Path, tag: str, existing_tags: Iterable[str]) -> tuple[list[str], str]:
    """Return ``(problems, notes_body)``; an empty problem list means the tag may be released."""
    problems: list[str] = []
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if tag != f"v{version}":
        problems.append(f"tag {tag} does not match the pyproject.toml version {version}")

    _check_section(
        "CHANGELOG.md", _sections((root / "CHANGELOG.md").read_text(encoding="utf-8"), "## "), version, problems
    )
    notes = _check_section(
        "RELEASE_NOTES.md",
        _sections((root / "RELEASE_NOTES.md").read_text(encoding="utf-8"), "# Release "),
        version,
        problems,
    )

    others = sorted(
        {t[1:] for t in existing_tags if t != tag and t.startswith("v") and VERSION.fullmatch(t[1:])},
        key=version_key,
    )
    if VERSION.fullmatch(version) and others and version_key(version) <= version_key(others[-1]):
        problems.append(f"version {version} is not higher than the existing tag v{others[-1]}")
    return problems, notes or ""


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tag", required=True, help="the tag to release, e.g. v1.2.3")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root (default: the working directory)")
    parser.add_argument("--notes-out", type=Path, help="write the RELEASE_NOTES.md section body here")
    parser.add_argument(
        "--existing-tag",
        action="append",
        dest="existing_tags",
        help="an existing tag to compare against (repeatable); default: `git tag --list 'v*'` in the root",
    )
    args = parser.parse_args(argv)

    tags = args.existing_tags if args.existing_tags is not None else existing_release_tags(args.root)
    problems, notes = check_release(args.root, args.tag, tags)
    if problems:
        for problem in problems:
            print(f"release check failed: {problem}", file=sys.stderr)
        return 1
    if args.notes_out:
        args.notes_out.write_text(notes, encoding="utf-8")
    print(f"Releasing {args.tag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
