"""Deterministic file I/O helpers for evaluation artifacts."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


def ensure_dir(path: str | Path) -> Path:
    """Create and return a directory path."""

    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def read_jsonl(path: str | Path) -> list[Any]:
    """Read JSONL records, skipping blank lines."""

    records: list[Any] = []
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            records.append(json.loads(stripped))
    return records


def write_jsonl(path: str | Path, rows: Sequence[Any]) -> Path:
    """Write deterministic JSONL with sorted keys and trailing newline."""

    target = Path(path)
    ensure_dir(target.parent)
    with target.open("w", encoding="utf-8", newline="") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            handle.write("\n")
    return target


def write_json(path: str | Path, data: Any) -> Path:
    """Write deterministic JSON with sorted keys and a trailing newline."""

    target = Path(path)
    ensure_dir(target.parent)
    with target.open("w", encoding="utf-8", newline="") as handle:
        json.dump(data, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
    return target


def _normalize_fieldnames(rows: Sequence[Mapping[str, Any]], fieldnames: Sequence[str] | None) -> list[str]:
    if fieldnames is not None:
        return [str(name) for name in fieldnames]
    field_set: set[str] = set()
    for row in rows:
        field_set.update(str(key) for key in row.keys())
    return sorted(field_set)


def write_csv(
    path: str | Path,
    rows: Sequence[Mapping[str, Any]],
    fieldnames: Sequence[str] | None = None,
) -> Path:
    """Write deterministic CSV with stable field ordering."""

    target = Path(path)
    ensure_dir(target.parent)
    normalized_fieldnames = _normalize_fieldnames(rows, fieldnames)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=normalized_fieldnames, extrasaction="ignore", lineterminator="\n")
        if normalized_fieldnames:
            writer.writeheader()
            for row in rows:
                writer.writerow({name: row.get(name, "") for name in normalized_fieldnames})
    return target


def write_markdown_table(
    path: str | Path,
    rows: Sequence[Mapping[str, Any]],
    headers: Sequence[str] | None = None,
) -> Path:
    """Write a deterministic Markdown table."""

    target = Path(path)
    ensure_dir(target.parent)
    column_names = _normalize_fieldnames(rows, headers)
    lines: list[str] = []
    if column_names:
        lines.append("| " + " | ".join(column_names) + " |")
        lines.append("| " + " | ".join("---" for _ in column_names) + " |")
        for row in rows:
            lines.append(
                "| " + " | ".join(str(row.get(name, "")) for name in column_names) + " |"
            )
    content = "\n".join(lines)
    if content:
        content += "\n"
    target.write_text(content, encoding="utf-8", newline="")
    return target
