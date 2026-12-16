"""Contract tests for install.sh and uninstall.sh.

Every run uses scratch HOME / CODEX_HOME / install, data, state and backup roots, a
stub `crontab` first on PATH, and a stand-in interpreter that creates the install
venv and answers `pip` without touching the network. Nothing reads or writes the
real ~/.codex, crontab or ~/.local.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

REPO = Path(__file__).resolve().parents[1]
TAG = "# codex-issue-memory backup"
DATA_MARKER = ".codex-issue-memory-data"
BEGIN, A_BEGIN = "# >>> codex-issue-memory >>>", "<!-- >>> codex-issue-memory >>> -->"
USER_CONFIG = '# mine\nmodel = "gpt-5"\n\n[mcp_servers.other]\ncommand = "x"\n'
USER_AGENTS = "# My global instructions\n\nBe terse.\n"
FLAGS = ["--dry-run", "--register-codex", "--enable-backup", "--no-agents-md", "--help"]

CRONTAB_STUB = """#!/bin/sh
echo "crontab $*" >> "$CRON_LOG"
case "${1:-}" in
  -l) if [ -f "$CRON_STATE" ]; then cat "$CRON_STATE"; else echo "no crontab" >&2; exit 1; fi ;;
  -) if [ "${CRON_FAIL:-0}" = 1 ]; then cat > /dev/null; exit 1; fi; cat > "$CRON_STATE" ;;
esac
exit 0
"""

# Stands in for the system python: `-m venv DIR` makes a venv whose python answers
# `-m pip ...` with success and runs everything else on the test interpreter.
FAKE_PYTHON = """#!/bin/sh
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
  mkdir -p "$3/bin"
  {
    echo '#!/bin/sh'
    echo 'if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then exit 0; fi'
    echo 'PYTHONPATH="%(src)s" exec "%(real)s" "$@"'
  } > "$3/bin/python"
  chmod +x "$3/bin/python"
  exit 0
fi
exec "%(real)s" "$@"
"""


def sha_tree(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not root.exists():
        return out
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_symlink():
            out[rel] = "link:" + os.readlink(path)
        elif path.is_dir():
            out[rel] = "dir"
        else:
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class World:
    def __init__(self, base: Path, source: Path) -> None:
        self.base = base
        self.source = source
        self.world = base / "world"
        self.home = self.world / "home"
        self.codex = self.home / ".codex"
        self.install = self.world / "install root"
        self.data = self.world / "data"
        self.state = self.world / "state"
        self.backups = self.data / "backups"
        self.tools = base / "tools"
        self.cron_log = base / "cron.log"
        self.cron_state = base / "cron.state"
        self.tools.mkdir()
        self.home.mkdir(parents=True)
        (self.tools / "crontab").write_text(CRONTAB_STUB)
        (self.tools / "crontab").chmod(0o755)
        fake = self.tools / "fake-python"
        fake.write_text(FAKE_PYTHON % {"src": str(source / "src"), "real": sys.executable})
        fake.chmod(0o755)
        self.fake_python = fake

    def env(self, **extra: str) -> dict[str, str]:
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.tools}:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "CODEX_HOME": str(self.codex),
            "INSTALL_ROOT": str(self.install),
            "DATA_ROOT": str(self.data),
            "STATE_ROOT": str(self.state),
            "BACKUP_ROOT": str(self.backups),
            "SKIP_DEP_INSTALL": "1",
            "PYTHON_BIN": str(self.fake_python),
            "CRON_LOG": str(self.cron_log),
            "CRON_STATE": str(self.cron_state),
        }
        env.update(extra)
        return env

    def run(
        self,
        script: str,
        args: tuple[str, ...] = (),
        root: Path | None = None,
        extra: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str((root or self.source) / script), *args],
            cwd=self.base, env=self.env(**(extra or {})), capture_output=True, text=True, check=False,
        )  # fmt: skip

    def install_cmd(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return self.run("install.sh", args, extra=extra)

    def uninstall_cmd(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return self.run("uninstall.sh", args, root=self.install, extra=extra)

    def seed_codex(self, config: str | None = USER_CONFIG, agents: str | None = USER_AGENTS) -> None:
        self.codex.mkdir(parents=True, exist_ok=True)
        if config is not None:
            (self.codex / "config.toml").write_text(config)
        if agents is not None:
            (self.codex / "AGENTS.md").write_text(agents)

    def cron_calls(self) -> str:
        return self.cron_log.read_text() if self.cron_log.exists() else ""

    def everything(self) -> dict[str, str]:
        return sha_tree(self.world)


@pytest.fixture(scope="module")
def source_tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A small copy of the repo's installable files (so each install copies little)."""
    dest = tmp_path_factory.mktemp("source") / "bundle"
    dest.mkdir()
    for name in ("install.sh", "uninstall.sh", "pyproject.toml"):
        if (REPO / name).exists():
            shutil.copy2(REPO / name, dest / name)
    shutil.copytree(REPO / "scripts", dest / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPO / "src", dest / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    shutil.copytree(REPO / "skills", dest / "skills")
    # Things the copy must leave out (at the top level) and must keep (nested).
    for leftover in (".git/HEAD", "venv/pyvenv.cfg", ".venv/pyvenv.cfg", "_PRIVATE-notes/notes.md", "docs/venv/keep.txt"):
        (dest / leftover).parent.mkdir(parents=True, exist_ok=True)
        (dest / leftover).write_text("x")
    return dest


@pytest.fixture
def w(tmp_path: Path, source_tree: Path) -> World:
    return World(tmp_path, source_tree)


# --------------------------------------------------------------------- dry run


def test_dry_run_writes_nothing_and_lists_the_actions(w: World) -> None:
    w.seed_codex()
    before = w.everything()
    result = w.install_cmd("--dry-run", "--register-codex", "--enable-backup")
    assert result.returncode == 0, result.stderr
    assert w.everything() == before
    assert not w.install.exists() and not w.data.exists() and not w.state.exists()
    assert w.cron_calls() == ""
    planned = [line for line in result.stdout.splitlines() if line.startswith("[dry-run] would")]
    text = "\n".join(planned)
    for needle in (str(w.install), str(w.data), "rsync", "venv", "install.env", "init-db",
                   "config.toml", "AGENTS.md", "crontab", DATA_MARKER):  # fmt: skip
        assert needle in text, needle
    assert "nothing was written" in result.stdout


def test_dry_run_default_does_not_plan_codex_or_cron(w: World) -> None:
    result = w.install_cmd("--dry-run")
    assert result.returncode == 0, result.stderr
    planned = "\n".join(line for line in result.stdout.splitlines() if line.startswith("[dry-run] would"))
    assert "config.toml" not in planned and "crontab" not in planned
    assert not w.codex.exists()


def test_dry_run_over_an_existing_install_writes_nothing(w: World) -> None:
    assert w.install_cmd().returncode == 0
    w.seed_codex()
    before = w.everything()
    result = w.install_cmd("--dry-run", "--register-codex", "--enable-backup")
    assert result.returncode == 0, result.stderr
    assert w.everything() == before
    assert w.cron_calls() == ""
    assert "database" in result.stdout.lower()


# --------------------------------------------------------------------- default install


def test_default_install_does_not_touch_codex_or_cron(w: World) -> None:
    w.seed_codex()
    cfg, agents = (w.codex / "config.toml").read_bytes(), (w.codex / "AGENTS.md").read_bytes()
    result = w.install_cmd()
    assert result.returncode == 0, result.stderr + result.stdout
    assert (w.codex / "config.toml").read_bytes() == cfg
    assert (w.codex / "AGENTS.md").read_bytes() == agents
    assert sorted(p.name for p in w.codex.iterdir()) == ["AGENTS.md", "config.toml"]
    assert w.cron_calls() == ""
    assert (w.install / ".codex-issue-memory-install").is_file()
    env_file = (w.install / "config" / "install.env").read_text()
    assert "export ISSUE_MEMORY_MAX_MCP_INSTANCES=0\n" in env_file
    assert (w.data / "issue_memory.sqlite3").is_file()
    for left_out in ("venv", ".git", "_PRIVATE-notes"):
        assert not (w.install / left_out).exists(), left_out
    assert (w.install / "docs" / "venv" / "keep.txt").is_file()  # only top-level names are excluded
    assert "--register-codex" in result.stdout  # tells the user how to opt in


def test_default_install_does_not_create_an_absent_codex_home(w: World) -> None:
    assert w.install_cmd().returncode == 0
    assert not w.codex.exists()


def test_register_codex_and_enable_backup_each_write_exactly_one_entry(w: World) -> None:
    w.seed_codex()
    for _ in range(2):  # the second run must not duplicate anything
        result = w.install_cmd("--register-codex", "--enable-backup")
        assert result.returncode == 0, result.stderr + result.stdout
    config = (w.codex / "config.toml").read_text()
    agents = (w.codex / "AGENTS.md").read_text()
    assert config.count(BEGIN) == 1 and config.count("[mcp_servers.issue_memory]\n") == 1
    head, tail = USER_CONFIG.split("[mcp_servers.other]", 1)  # the block sits before the first table
    assert config.startswith(head + BEGIN) and config.endswith("\n[mcp_servers.other]" + tail)
    assert agents.startswith(USER_AGENTS)
    assert agents.count(A_BEGIN) == 1
    tagged = [line for line in w.cron_state.read_text().splitlines() if TAG in line]
    assert len(tagged) == 1 and str(w.install / "scripts" / "run_backup.sh") in tagged[0]


def test_no_agents_md_skips_only_the_agents_file(w: World) -> None:
    w.seed_codex()
    result = w.install_cmd("--register-codex", "--no-agents-md")
    assert result.returncode == 0, result.stderr
    assert (w.codex / "config.toml").read_text().count(BEGIN) == 1
    assert (w.codex / "AGENTS.md").read_text() == USER_AGENTS


def test_unmarked_issue_memory_table_aborts_registration_with_a_message(w: World) -> None:
    mine = '[mcp_servers.issue_memory]\ncommand = "mine"\n'
    w.seed_codex(config=mine)
    result = w.install_cmd("--register-codex")
    assert result.returncode != 0
    assert "mcp_servers.issue_memory" in result.stderr
    assert (w.codex / "config.toml").read_text() == mine
    assert (w.codex / "AGENTS.md").read_text() == USER_AGENTS


def test_a_cron_failure_is_reported_with_a_non_zero_exit(w: World) -> None:
    result = w.install_cmd("--enable-backup", CRON_FAIL="1")
    assert result.returncode == 3
    assert "cron backup was not installed" in result.stderr
    assert (w.install / ".codex-issue-memory-install").is_file()


def test_no_script_runs_sudo() -> None:
    command = re.compile(r"(^|[;&|(]\s*)sudo\b")
    for path in [REPO / "install.sh", REPO / "uninstall.sh", *(REPO / "scripts").glob("*.sh")]:
        if path.exists():
            for line in path.read_text().splitlines():
                assert not command.search(line.strip()), (path, line)


# --------------------------------------------------------------------- argument handling


@pytest.mark.parametrize("args", [["--bogus"], ["--install-only"], ["stray"], ["--dry-run=1"], ["--register-codex", "--nope"]])
def test_unknown_arguments_exit_2_and_write_nothing(w: World, args: list[str]) -> None:
    w.seed_codex()
    before = w.everything()
    result = w.install_cmd(*args)
    assert result.returncode == 2
    assert "Usage" in result.stderr
    assert w.everything() == before
    assert w.cron_calls() == ""


def test_help_lists_every_flag_and_writes_nothing(w: World) -> None:
    before = w.everything()
    result = w.install_cmd("--help")
    assert result.returncode == 0
    for flag in FLAGS:
        assert flag in result.stdout
    assert w.everything() == before and w.cron_calls() == ""
    assert "--purge-data" in w.run("uninstall.sh", ("--help",)).stdout


def test_a_non_empty_install_root_without_the_marker_is_refused(w: World) -> None:
    w.install.mkdir(parents=True)
    (w.install / "precious.txt").write_text("not ours")
    before = w.everything()
    result = w.install_cmd()
    assert result.returncode == 1
    assert "codex-issue-memory-install" in result.stderr
    assert w.everything() == before


def test_an_empty_existing_install_root_is_accepted(w: World) -> None:
    w.install.mkdir(parents=True)
    assert w.install_cmd().returncode == 0


def test_home_is_still_refused_as_install_root(w: World) -> None:
    result = w.install_cmd(INSTALL_ROOT=str(w.home))
    assert result.returncode == 1 and "Refusing destructive copy" in result.stderr


# --------------------------------------------------------------------- uninstall


def test_uninstall_restores_the_user_files_and_keeps_the_data(w: World) -> None:
    w.seed_codex()
    w.cron_state.write_text("0 1 * * * echo mine\n")
    pre = {n: (w.codex / n).read_bytes() for n in ("config.toml", "AGENTS.md")}
    assert w.install_cmd("--register-codex", "--enable-backup").returncode == 0
    assert (w.codex / "config.toml").read_bytes() != pre["config.toml"]
    result = w.uninstall_cmd()
    assert result.returncode == 0, result.stderr + result.stdout
    for name, content in pre.items():
        assert (w.codex / name).read_bytes() == content
    assert w.cron_state.read_text() == "0 1 * * * echo mine\n"
    assert not w.install.exists()
    assert (w.data / "issue_memory.sqlite3").is_file() and w.state.exists()


def test_uninstall_purge_data_removes_data_state_and_backups(w: World) -> None:
    assert w.install_cmd().returncode == 0
    result = w.uninstall_cmd("--purge-data")
    assert result.returncode == 0, result.stderr
    assert not w.data.exists() and not w.state.exists() and not w.backups.exists() and not w.install.exists()
    assert w.home.exists()


def test_uninstall_dry_run_writes_nothing(w: World) -> None:
    w.seed_codex()
    assert w.install_cmd("--register-codex", "--enable-backup").returncode == 0
    before = w.everything()
    cron_before = w.cron_state.read_text()
    result = w.uninstall_cmd("--dry-run", "--purge-data")
    assert result.returncode == 0, result.stderr
    assert w.everything() == before and w.cron_state.read_text() == cron_before
    assert "[dry-run] would" in result.stdout and "nothing was removed" in result.stdout
    assert "crontab -" not in w.cron_calls().splitlines()[-1:]  # the last call was a read, not a write


def test_uninstall_unknown_flag_exits_2_without_changes(w: World) -> None:
    assert w.install_cmd("--register-codex").returncode == 0
    before = w.everything()
    result = w.uninstall_cmd("--keep-data")
    assert result.returncode == 2 and "Usage" in result.stderr
    assert w.everything() == before


def test_uninstall_will_not_delete_a_root_without_the_marker(w: World) -> None:
    w.install.mkdir(parents=True)
    (w.install / "precious.txt").write_text("not ours")
    result = w.run("uninstall.sh", root=w.source)
    assert result.returncode == 0, result.stderr
    assert (w.install / "precious.txt").read_text() == "not ours"
    assert "codex-issue-memory-install" in result.stdout


def test_uninstall_refuses_dangerous_purge_targets(w: World) -> None:
    assert w.install_cmd().returncode == 0
    result = w.uninstall_cmd("--purge-data", DATA_ROOT=str(w.home))
    assert result.returncode == 1 and w.home.exists()


# --------------------------------------------------------------------- data-root ownership


def foreign_dir(w: World, name: str = "foreign") -> Path:
    """A non-empty directory that install.sh never created."""
    path = w.world / name
    path.mkdir(parents=True)
    (path / "precious.txt").write_text("not ours")
    (path / "sub").mkdir()
    (path / "sub" / "deep.txt").write_text("also not ours")
    return path


def test_install_writes_the_ownership_marker_into_all_three_roots(w: World) -> None:
    assert w.install_cmd().returncode == 0
    for root in (w.data, w.state, w.backups):
        assert (root / DATA_MARKER).is_file(), root


def test_install_over_existing_roots_marks_them_too(w: World) -> None:
    for root in (w.data, w.state):
        root.mkdir(parents=True)
    assert w.install_cmd().returncode == 0
    assert (w.data / DATA_MARKER).is_file() and (w.state / DATA_MARKER).is_file()


def test_purge_data_leaves_an_unmarked_data_root_alone(w: World) -> None:
    assert w.install_cmd().returncode == 0
    foreign = foreign_dir(w)
    before = sha_tree(foreign)
    result = w.uninstall_cmd("--purge-data", DATA_ROOT=str(foreign))
    assert result.returncode == 1
    assert sha_tree(foreign) == before
    assert str(foreign) in result.stderr and DATA_MARKER in result.stderr
    assert not w.state.exists() and not w.backups.exists()  # the roots that are ours still go
    assert not w.install.exists()


def test_purge_data_refuses_legacy_roots_and_says_how_to_mark_them(w: World) -> None:
    assert w.install_cmd().returncode == 0
    for root in (w.data, w.state, w.backups):
        (root / DATA_MARKER).unlink()  # what an install made before the marker looks like
    before = w.everything()
    result = w.uninstall_cmd("--purge-data")
    assert result.returncode == 1
    for root in (w.data, w.state, w.backups):
        assert f'touch "{root}/{DATA_MARKER}"' in result.stderr, root
    assert (w.data / "issue_memory.sqlite3").is_file() and w.state.is_dir()
    after = w.everything()
    assert {k: v for k, v in after.items() if not k.startswith("install root")} == {
        k: v for k, v in before.items() if not k.startswith("install root")
    }
    # After the hinted `touch` the purge goes through (the install root is already gone,
    # so the script is run from the source bundle).
    for root in (w.data, w.state, w.backups):
        (root / DATA_MARKER).touch()
    assert w.run("uninstall.sh", ("--purge-data",)).returncode == 0
    assert not w.data.exists() and not w.state.exists()


def test_purge_data_refuses_a_symlinked_root_and_leaves_the_target(w: World) -> None:
    assert w.install_cmd().returncode == 0
    target = foreign_dir(w)
    (target / DATA_MARKER).write_text("marked, so only the link check can stop the purge")
    link = w.world / "data-link"
    link.symlink_to(target, target_is_directory=True)
    before = sha_tree(target)
    result = w.uninstall_cmd("--purge-data", DATA_ROOT=str(link))
    assert result.returncode == 1
    assert link.is_symlink() and sha_tree(target) == before
    assert "symbolic link" in result.stderr and str(link) in result.stderr
    slashed = w.run("uninstall.sh", ("--purge-data",), extra={"DATA_ROOT": f"{link}/"})  # a trailing slash follows the link
    assert slashed.returncode == 1 and link.is_symlink() and sha_tree(target) == before


def test_purge_data_refuses_a_root_that_contains_the_install_root(w: World) -> None:
    box = w.base / "box"
    env = {"INSTALL_ROOT": str(box / "install"), "BACKUP_ROOT": str(box)}
    assert w.install_cmd(**env).returncode == 0
    assert (box / DATA_MARKER).is_file()  # marked, so only the containment check can stop the purge
    result = w.run("uninstall.sh", ("--purge-data",), root=box / "install", extra=env)
    assert result.returncode == 1
    assert (box / DATA_MARKER).is_file() and "install root" in result.stderr


def test_purge_data_refuses_a_root_that_contains_codex_home(w: World) -> None:
    holder = w.base / "holder"
    env = {"CODEX_HOME": str(holder / ".codex"), "STATE_ROOT": str(holder)}
    w.seed_codex()
    assert w.install_cmd(**env).returncode == 0
    (holder / ".codex").mkdir()
    (holder / ".codex" / "config.toml").write_text(USER_CONFIG)
    result = w.uninstall_cmd("--purge-data", **env)
    assert result.returncode == 1
    assert (holder / ".codex" / "config.toml").read_text() == USER_CONFIG
    assert "Codex home" in result.stderr


def test_purge_data_dry_run_reports_the_refusal_and_writes_nothing(w: World) -> None:
    assert w.install_cmd().returncode == 0
    foreign = foreign_dir(w)
    before = w.everything()
    result = w.uninstall_cmd("--dry-run", "--purge-data", DATA_ROOT=str(foreign))
    assert result.returncode == 1  # the real run would end the same way
    assert w.everything() == before
    assert f"would NOT delete {foreign}" in result.stdout
    assert f"would delete {w.state} (--purge-data)" in result.stdout


def test_purge_data_dry_run_over_marked_roots_exits_0_and_writes_nothing(w: World) -> None:
    assert w.install_cmd().returncode == 0
    before = w.everything()
    result = w.uninstall_cmd("--dry-run", "--purge-data")
    assert result.returncode == 0, result.stderr
    assert w.everything() == before


# --------------------------------------------------------------------- install refuses foreign roots


ROOT_VARS = ["DATA_ROOT", "STATE_ROOT", "BACKUP_ROOT"]


def mark_legacy(w: World) -> None:
    """Turn a fresh install into what one made before the marker existed looks like."""
    for root in (w.data, w.state, w.backups):
        (root / DATA_MARKER).unlink()


@pytest.mark.parametrize("flags", [(), ("--dry-run",)])
@pytest.mark.parametrize("var", ROOT_VARS)
def test_install_refuses_a_non_empty_foreign_root_and_writes_nothing(w: World, var: str, flags: tuple[str, ...]) -> None:
    foreign = foreign_dir(w)
    (foreign / "notes.txt").write_text("mine")
    before = w.everything()
    result = w.install_cmd(*flags, **{var: str(foreign)})
    assert result.returncode == 1
    assert str(foreign) in result.stderr and var in result.stderr and f'touch "{foreign}/{DATA_MARKER}"' in result.stderr
    assert w.everything() == before  # no marker, no other directory, nothing else
    assert w.cron_calls() == ""


def test_install_refuses_a_root_that_is_not_a_directory(w: World) -> None:
    afile = w.base / "afile"
    afile.write_text("x")
    result = w.install_cmd(STATE_ROOT=str(afile))
    assert result.returncode == 1 and "not a directory" in result.stderr
    assert not w.install.exists()


def test_install_names_every_refused_root(w: World) -> None:
    one, two = foreign_dir(w, "one"), foreign_dir(w, "two")
    result = w.install_cmd(DATA_ROOT=str(one), STATE_ROOT=str(two), BACKUP_ROOT=str(w.base / "fresh"))
    assert result.returncode == 1
    assert str(one) in result.stderr and str(two) in result.stderr and str(w.base / "fresh") not in result.stderr


def test_install_adopts_a_foreign_root_after_the_hinted_touch(w: World) -> None:
    foreign = foreign_dir(w)
    (foreign / DATA_MARKER).touch()
    result = w.install_cmd(DATA_ROOT=str(foreign), BACKUP_ROOT=str(w.backups))
    assert result.returncode == 0, result.stderr
    assert (foreign / "precious.txt").read_text() == "not ours" and (foreign / "issue_memory.sqlite3").is_file()


def test_install_marks_a_legacy_install_that_holds_its_own_files(w: World) -> None:
    assert w.install_cmd().returncode == 0
    mark_legacy(w)
    (w.backups / "issue_memory_20250101T000000Z.sqlite3").write_text("x")
    (w.backups / "issue_memory_20250101T000000Z.json").write_text("{}")
    for name in ("mcp_slots", "reports"):
        (w.state / name).mkdir(exist_ok=True)
    (w.state / "calibration_profile.json").write_text("{}")
    (w.state / "issue_memory_mcp_status.json").write_text("{}")
    result = w.install_cmd()
    assert result.returncode == 0, result.stderr
    for root in (w.data, w.state, w.backups):
        assert (root / DATA_MARKER).is_file(), root
    assert (w.backups / "issue_memory_20250101T000000Z.json").is_file()


def test_install_refuses_a_legacy_state_root_with_one_foreign_entry(w: World) -> None:
    assert w.install_cmd().returncode == 0
    mark_legacy(w)
    (w.state / "notes.txt").write_text("mine")
    before = w.everything()
    result = w.install_cmd()
    assert result.returncode == 1 and str(w.state) in result.stderr and str(w.data) not in result.stderr
    assert w.everything() == before


def test_install_refuses_a_legacy_backup_root_with_a_foreign_file(w: World) -> None:
    assert w.install_cmd().returncode == 0
    mark_legacy(w)
    (w.backups / "issue_memory_1.sqlite3").write_text("x")
    (w.backups / "holiday.jpg").write_text("mine")
    result = w.install_cmd()
    assert result.returncode == 1 and str(w.backups) in result.stderr
    assert not (w.backups / DATA_MARKER).exists()


def test_reinstall_over_marked_roots_still_works(w: World) -> None:
    assert w.install_cmd().returncode == 0
    (w.data / "notes.txt").write_text("kept")
    (w.state / "notes.txt").write_text("kept")
    result = w.install_cmd()
    assert result.returncode == 0, result.stderr
    assert (w.data / "notes.txt").read_text() == "kept"


# --------------------------------------------------------------------- lint, docs, guard


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_shellcheck_is_clean() -> None:
    scripts = [str(p) for p in (REPO / "install.sh", REPO / "uninstall.sh", *sorted((REPO / "scripts").glob("*.sh"))) if p.exists()]
    result = subprocess.run(["shellcheck", *scripts], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout


def test_installation_doc_names_every_flag() -> None:
    text = (REPO / "docs" / "INSTALLATION.md").read_text()
    for flag in [*FLAGS, "--purge-data", "uninstall.sh", ".codex-issue-memory-install"]:
        assert flag in text, flag


def test_conftest_guard_rejects_the_real_codex_home(tmp_path: Path) -> None:
    import pwd

    shutil.copy2(REPO / "tests" / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_probe.py").write_text("def test_probe():\n    assert True\n")
    real = Path(pwd.getpwuid(os.getuid()).pw_dir, ".codex")

    def run(codex_home: Path) -> subprocess.CompletedProcess[str]:
        env = {"PATH": os.environ["PATH"], "CODEX_HOME": str(codex_home), "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp_path), str(tmp_path)],
            cwd=tmp_path, env=env, capture_output=True, text=True, check=False,
        )  # fmt: skip

    bad = run(real)
    assert bad.returncode != 0 and "real ~/.codex" in bad.stdout
    assert run(tmp_path / "scratch-codex").returncode == 0


# --------------------------------------------------------------------- symlinks, nesting, quoting


@pytest.mark.parametrize("var", ["INSTALL_ROOT", "DATA_ROOT", "STATE_ROOT"])
def test_a_root_given_as_a_symlink_to_a_foreign_directory_is_refused(w: World, var: str) -> None:
    foreign = foreign_dir(w)
    link = w.world / "link"
    link.symlink_to(foreign, target_is_directory=True)
    before = w.everything()
    result = w.install_cmd(**{var: str(link)})
    assert result.returncode == 1 and str(link) in result.stderr
    assert w.everything() == before


def test_an_install_root_that_leads_to_a_parent_of_home_is_refused(w: World) -> None:
    (w.home / "cv.txt").write_text("mine")
    link = w.base / "link"
    link.symlink_to(w.world, target_is_directory=True)
    before = w.everything()
    for root in (w.world, link):
        result = w.install_cmd(INSTALL_ROOT=str(root))
        assert result.returncode == 1 and "parents" in result.stderr
    assert w.everything() == before


@pytest.mark.parametrize("var", ["DATA_ROOT", "STATE_ROOT", "BACKUP_ROOT", "CODEX_HOME"])
def test_install_refuses_a_root_or_codex_home_inside_the_install_root(w: World, var: str) -> None:
    before = w.everything()
    result = w.install_cmd(**{var: str(w.install / "inside")})
    assert result.returncode == 1 and var in result.stderr and "inside INSTALL_ROOT" in result.stderr
    assert w.everything() == before


def test_plain_uninstall_refuses_when_data_lives_inside_the_install_root(w: World) -> None:
    assert w.install_cmd().returncode == 0
    inside = w.install / "data"
    inside.mkdir()
    (inside / "issue_memory.sqlite3").write_text("my memory")
    w.cron_state.write_text("0 1 * * * echo mine\n")
    before = w.everything()
    result = w.uninstall_cmd(DATA_ROOT=str(inside))
    assert result.returncode == 1 and "inside the install root" in result.stderr
    assert w.everything() == before and w.cron_calls() == ""


def test_a_pipe_in_one_root_does_not_hide_another_root_from_the_check(w: World) -> None:
    foreign = foreign_dir(w)
    result = w.install_cmd(DATA_ROOT=f"{w.world}/p|{foreign}", STATE_ROOT=str(foreign))
    assert result.returncode == 1 and f"STATE_ROOT={foreign}" in result.stderr
    assert not (foreign / DATA_MARKER).exists()


def test_shell_syntax_in_a_root_is_stored_verbatim_and_never_run(w: World) -> None:
    odd = w.world / 'd$(touch PWNED)`touch PWNED2`"q\'s'
    assert w.install_cmd(DATA_ROOT=str(odd), BACKUP_ROOT=str(w.backups)).returncode == 0
    assert not (w.base / "PWNED").exists() and not (w.base / "PWNED2").exists()
    assert (odd / "issue_memory.sqlite3").is_file()
    env_file = w.install / "config" / "install.env"
    read_back = subprocess.run(
        ["bash", "-c", 'source "$1" && printf %s "$DATA_ROOT"', "_", str(env_file)],
        cwd=w.base, capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert read_back.stdout == str(odd) and not (w.base / "PWNED").exists()


@pytest.mark.parametrize("extra", ["thesis.tex", "issue_memory.sqlite3-journal.bak", "notes"])
def test_install_refuses_a_legacy_data_root_holding_anything_else(w: World, extra: str) -> None:
    w.data.mkdir(parents=True)
    for name in ("issue_memory.sqlite3", "issue_memory.sqlite3-wal", "issue_memory.sqlite3-shm"):
        (w.data / name).write_text("db")
    (w.data / extra).write_text("mine")
    before = w.everything()
    result = w.install_cmd()
    assert result.returncode == 1 and f"DATA_ROOT={w.data}" in result.stderr
    assert w.everything() == before


def test_install_refuses_a_root_whose_marker_is_a_symlink(w: World) -> None:
    w.data.mkdir(parents=True)
    (w.data / "issue_memory.sqlite3").write_text("db")
    victim = w.world / "victim.txt"
    victim.write_text("precious")
    (w.data / DATA_MARKER).symlink_to(victim)
    result = w.install_cmd()
    assert result.returncode == 1 and "not a regular file" in result.stderr
    assert victim.read_text() == "precious"


def test_purge_data_refuses_a_root_whose_marker_file_is_a_symlink(w: World) -> None:
    assert w.install_cmd().returncode == 0
    elsewhere = w.world / "elsewhere"
    elsewhere.write_text("a regular file, reached through a link")
    (w.data / DATA_MARKER).unlink()
    (w.data / DATA_MARKER).symlink_to(elsewhere)
    result = w.uninstall_cmd("--purge-data")
    assert result.returncode == 1 and f"Not deleting {w.data}" in result.stderr
    assert (w.data / "issue_memory.sqlite3").is_file() and elsewhere.is_file()


@pytest.mark.parametrize("suffix", ["//", "/.", "/./"])
def test_purge_data_refuses_a_symlinked_root_however_it_is_spelled(w: World, suffix: str) -> None:
    assert w.install_cmd().returncode == 0
    link = w.world / "data-link"
    link.symlink_to(w.data, target_is_directory=True)
    result = w.uninstall_cmd("--purge-data", DATA_ROOT=f"{link}{suffix}")
    assert result.returncode == 1 and "symbolic link" in result.stderr
    assert link.is_symlink() and (w.data / DATA_MARKER).is_file() and (w.data / "issue_memory.sqlite3").is_file()


FOREIGN_CRON = "0 3 * * * rsync -a $HOME/.local/share/codex-issue-memory backup:/srv/mirror\n"


def test_only_the_tagged_cron_line_is_replaced_or_removed(w: World) -> None:
    w.cron_state.write_text(FOREIGN_CRON)
    assert w.install_cmd("--enable-backup").returncode == 0
    assert w.install_cmd("--enable-backup").returncode == 0
    lines = w.cron_state.read_text().splitlines()
    assert lines[0] == FOREIGN_CRON.strip() and len(lines) == 2 and lines[1].endswith(TAG)
    assert w.uninstall_cmd().returncode == 0
    assert w.cron_state.read_text() == FOREIGN_CRON


def test_a_newline_in_a_path_never_reaches_the_crontab(w: World) -> None:
    result = w.install_cmd("--enable-backup", INSTALL_ROOT=str(w.world / "in\n* * * * * touch /tmp/x #"))
    assert result.returncode == 3 and "newline" in result.stderr
    assert not w.cron_state.exists()


def test_a_failing_tool_exits_1_not_with_its_own_status(w: World) -> None:
    failing = w.tools / "failing-python"
    failing.write_text("#!/bin/sh\nexit 3\n")
    failing.chmod(0o755)
    result = w.install_cmd(PYTHON_BIN=str(failing))
    assert result.returncode == 1 and "failed step" in result.stderr


# ----------------------------------------------------------- hardening against concurrent and foreign edits

USER_CRON = "0 1 * * * /usr/bin/user-job-one\n30 2 * * * /usr/bin/user-job-two\n"


def crontab_writes(w: World) -> list[str]:
    return [line for line in w.cron_calls().splitlines() if line == "crontab -"]


def test_uninstall_keeps_everything_when_the_codex_files_cannot_be_unregistered(w: World) -> None:
    w.seed_codex()
    assert w.install_cmd("--register-codex", "--enable-backup").returncode == 0
    config = w.codex / "config.toml"
    config.write_text(config.read_text() + "\n" + BEGIN + "\n")  # a stray marker: unregistering refuses
    before, cron_before = w.everything(), w.cron_state.read_text()
    result = w.uninstall_cmd("--purge-data")
    assert result.returncode == 1
    assert "Nothing else was removed" in result.stderr
    assert w.everything() == before and w.cron_state.read_text() == cron_before


def test_a_crontab_that_cannot_be_read_is_never_replaced(w: World) -> None:
    w.cron_state.write_text(USER_CRON)
    stub = w.tools / "crontab"
    stub.write_text(CRONTAB_STUB.replace(
        'cat "$CRON_STATE"; else', 'echo "crontab: cannot open crontab: Resource temporarily unavailable" >&2; exit 1; else'
    ))  # fmt: skip
    result = w.install_cmd("--enable-backup")
    assert result.returncode == 3 and "could not read the current crontab" in result.stderr
    assert w.cron_state.read_text() == USER_CRON and crontab_writes(w) == []


def test_the_previous_crontab_is_saved_before_it_is_replaced(w: World) -> None:
    w.cron_state.write_text(USER_CRON)
    assert w.install_cmd("--enable-backup").returncode == 0
    lines = w.cron_state.read_text().splitlines()
    assert lines[:2] == USER_CRON.splitlines() and lines[2].endswith(TAG)
    [saved] = (w.state / "log").glob("crontab.codex-issue-memory.bak.*")
    assert saved.read_text() == USER_CRON
    assert w.install_cmd("--enable-backup").returncode == 0  # unchanged: no second copy, no write
    assert len(list((w.state / "log").glob("crontab.codex-issue-memory.bak.*"))) == 1
    assert len(crontab_writes(w)) == 1


@pytest.mark.parametrize("char", ["$", "`", '"', "\\", ";", "&", "|", "<", ">", "'"])
def test_a_root_path_the_cron_shell_would_parse_is_refused(w: World, char: str) -> None:
    result = w.install_cmd("--enable-backup", STATE_ROOT=str(w.world / f"st{char}(touch PWNED)"))
    assert result.returncode == 3 and "Refusing to add the cron entry" in result.stderr
    assert crontab_writes(w) == [] and not w.cron_state.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can list any directory")
@pytest.mark.parametrize("var", ["DATA_ROOT", "INSTALL_ROOT"])
def test_a_non_empty_root_that_cannot_be_listed_is_refused(w: World, var: str) -> None:
    unlistable = w.world / "unlistable"
    unlistable.mkdir(parents=True)
    (unlistable / "thesis.tex").write_text("mine")
    unlistable.chmod(0o300)
    try:
        result = w.install_cmd(**{var: str(unlistable)})
    finally:
        unlistable.chmod(0o700)
    assert result.returncode == 1 and "Refusing to install" in result.stderr
    assert sorted(p.name for p in unlistable.iterdir()) == ["thesis.tex"]
