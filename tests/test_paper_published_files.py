"""The 42 published result files are in the repository and equal the manifest.

``data/paper_published/reports_paper`` holds the result files of the arXiv v1 release of the
paper, byte for byte. ``tests/fixtures/paper_smoke_sha256.json`` lists their sha256 values;
``test_paper_smoke_reproduction.py`` compares what the pipeline regenerates with that manifest.
This test closes the loop the other way: the committed files themselves match the manifest,
so a reader can compare the pipeline output with the published files without trusting a
checksum list alone.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED = ROOT / "data" / "paper_published" / "reports_paper"
MANIFEST = ROOT / "tests" / "fixtures" / "paper_smoke_sha256.json"

# Names and paths that must not appear in a public file: a home directory, an e-mail address.
PRIVATE_TEXT = re.compile(r"/home/\w|/Users/\w|[\w.+-]+@[\w-]+\.[a-z]{2,}", re.IGNORECASE)


def _manifest() -> dict[str, str]:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]


def test_the_published_directory_holds_exactly_the_manifest_files() -> None:
    expected = _manifest()
    assert len(expected) == 42
    assert sorted(path.name for path in PUBLISHED.iterdir()) == sorted(expected)


def test_every_published_file_has_the_manifest_sha256() -> None:
    differing = [
        name
        for name, digest in _manifest().items()
        if hashlib.sha256((PUBLISHED / name).read_bytes()).hexdigest() != digest
    ]
    assert not differing, differing


def test_no_published_file_names_a_person_or_a_home_directory() -> None:
    hits = [
        path.name for path in sorted(PUBLISHED.iterdir()) if PRIVATE_TEXT.search(path.read_text(encoding="utf-8"))
    ]
    assert not hits, hits
