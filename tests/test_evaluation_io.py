from __future__ import annotations

import json
from pathlib import Path

from codex_issue_memory.evaluation.io import (
    ensure_dir,
    read_jsonl,
    write_csv,
    write_json,
    write_jsonl,
    write_markdown_table,
)


def test_json_and_jsonl_io_are_deterministic(tmp_path: Path) -> None:
    payload = {"b": 1, "a": [3, 2, 1]}
    rows = [{"z": 2, "a": 1}, {"b": "x"}]

    json_path = write_json(tmp_path / "nested" / "result.json", payload)
    jsonl_path = write_jsonl(tmp_path / "nested" / "rows.jsonl", rows)

    assert json_path.read_text(encoding="utf-8") == '{\n  "a": [\n    3,\n    2,\n    1\n  ],\n  "b": 1\n}\n'
    assert jsonl_path.read_text(encoding="utf-8") == '{"a":1,"z":2}\n{"b":"x"}\n'
    assert read_jsonl(jsonl_path) == [{"a": 1, "z": 2}, {"b": "x"}]


def test_csv_and_markdown_outputs_are_deterministic(tmp_path: Path) -> None:
    rows = [{"b": 2, "a": 1}, {"a": 3, "c": 4}]

    csv_path = write_csv(tmp_path / "table.csv", rows)
    markdown_path = write_markdown_table(tmp_path / "table.md", rows)

    assert csv_path.read_text(encoding="utf-8") == "a,b,c\n1,2,\n3,,4\n"
    assert markdown_path.read_text(encoding="utf-8") == (
        "| a | b | c |\n"
        "| --- | --- | --- |\n"
        "| 1 | 2 |  |\n"
        "| 3 |  | 4 |\n"
    )


def test_empty_safe_io_helpers(tmp_path: Path) -> None:
    ensured = ensure_dir(tmp_path / "artifacts" / "nested")
    assert ensured.exists()
    assert ensured.is_dir()

    empty_jsonl = write_jsonl(tmp_path / "empty.jsonl", [])
    empty_csv = write_csv(tmp_path / "empty.csv", [])
    empty_md = write_markdown_table(tmp_path / "empty.md", [])

    assert empty_jsonl.read_text(encoding="utf-8") == ""
    assert empty_csv.read_text(encoding="utf-8") == ""
    assert empty_md.read_text(encoding="utf-8") == ""

    empty_jsonl.write_text("\n" + json.dumps({"x": 1}) + "\n", encoding="utf-8")
    assert read_jsonl(empty_jsonl) == [{"x": 1}]
