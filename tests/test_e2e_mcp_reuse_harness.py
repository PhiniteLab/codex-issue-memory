from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from codex_issue_memory import e2e_mcp_reuse_harness as harness


ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "scripts" / "e2e_mcp_reuse_harness.py"


def test_e2e_mcp_reuse_harness_reports_expected_contract() -> None:
    # Without the real SDK the servers are a shim that exits at once: no verdict is possible.
    pytest.importorskip("mcp")
    proc = subprocess.run(
        [sys.executable, str(HARNESS), "--json", "--timeout", "10"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    verdict = payload["verdict"]
    assert verdict["main_started"] is True
    assert verdict["subagent_resolved_to_main"] is True
    assert verdict["duplicate_launch_rejected"] is True
    assert verdict["reuse_signal_emitted"] is True
    assert verdict["duplicate_preserved_single_owner_slot"] is True
    assert verdict["distinct_main_conversations_coexist"] is True
    assert sorted(verdict["active_owner_keys"]) == sorted(
        [payload["main_thread"], payload["sibling_main_thread"]]
    )
    assert payload["preferred_owner_key_env"] == "ISSUE_MEMORY_MAIN_CONVERSATION_KEY"

    resolution = payload["subagent_resolution"]
    assert resolution["owner_key_env"] == "CODEX_THREAD_ID"
    assert resolution["owner_key"] == payload["main_thread"]
    assert resolution["owner_role"] == "subagent"

    duplicate = payload["duplicate_launch"]
    assert duplicate["returncode"] == payload["duplicate_exit_code_expected"] == 75


def _fake_interpreter(tmp_path: Path, *, can_import_mcp: bool) -> str:
    """A stand-in for the server interpreter.

    ``-c`` is the harness preflight; anything else is the server launch, which exits
    with code 3 and a message, as a server that crashes at start would.
    """
    script = tmp_path / "fake-python"
    preflight = "exit 0" if can_import_mcp else "echo \"ModuleNotFoundError: No module named 'mcp'\" >&2; exit 1"
    script.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "-c" ]; then {preflight}; fi\n'
        "echo 'server crashed at start' >&2\n"
        "exit 3\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return str(script)


def test_interpreter_without_mcp_fails_fast_with_a_clear_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _fake_interpreter(tmp_path, can_import_mcp=False)
    monkeypatch.setattr(harness, "choose_repo_python", lambda _root: fake)

    started = time.monotonic()
    with pytest.raises(harness.HarnessError, match=r"cannot import 'mcp\.server\.fastmcp'"):
        harness.run_harness(timeout=10)
    assert time.monotonic() - started < 3


def test_server_that_exits_early_is_reported_with_its_exit_code_and_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _fake_interpreter(tmp_path, can_import_mcp=True)
    monkeypatch.setattr(harness, "choose_repo_python", lambda _root: fake)

    started = time.monotonic()
    with pytest.raises(harness.HarnessError, match=r"exited early with code 3.*server crashed at start"):
        harness.run_harness(timeout=10)
    assert time.monotonic() - started < 5


def test_main_reports_a_harness_error_on_stderr_and_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake_interpreter(tmp_path, can_import_mcp=False)
    monkeypatch.setattr(harness, "choose_repo_python", lambda _root: fake)

    assert harness.main(["--timeout", "10"]) == 2
    captured = capsys.readouterr()
    assert "mcp.server.fastmcp" in captured.err
    assert captured.out == ""
