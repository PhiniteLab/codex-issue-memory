"""RSCB-MC shadow mode: it logs the action it would take and changes nothing returned."""

from __future__ import annotations

import copy
import json
import os
import random
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from codex_issue_memory.app import IssueMemoryApp
from codex_issue_memory.normalization import build_query_profile
from codex_issue_memory.rl.controller import RiskSensitiveMemoryController
from codex_issue_memory.settings import Settings
from codex_issue_memory.storage import IssueMemoryStore

REPO_ROOT = Path(__file__).resolve().parents[1]

MATCH_QUERY = (
    "FileNotFoundError: references/contractsDatabase.sqlite3 while running "
    "python -m app.main from another directory"
)
MATCH_COMMAND = "python -m app.main"
MATCH_FILE_PATH = "services/db_loader.py"
ABSTAIN_QUERY = "pytest fixture not found"
CANONICAL_FIX = "Resolve the SQLite path relative to __file__."


class RscbMcShadowModeTests(unittest.TestCase):
    _ENV_KEYS = (
        "ISSUE_MEMORY_HOME",
        "ISSUE_MEMORY_DB_PATH",
        "ISSUE_MEMORY_STATE_DIR",
        "ISSUE_MEMORY_BACKUP_DIR",
        "ISSUE_MEMORY_LOG_DIR",
        "ISSUE_MEMORY_TELEMETRY_ENABLED",
        "ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW",
    )

    def setUp(self) -> None:
        self._env_backup = {key: os.environ.get(key) for key in self._ENV_KEYS}
        self.temp_dir = tempfile.TemporaryDirectory(prefix="issue-memory-rscb-shadow-")
        self._app_count = 0

    def tearDown(self) -> None:
        self.temp_dir.cleanup()
        for key, value in self._env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _make_app(self, *, shadow: bool | None, telemetry: bool = True) -> IssueMemoryApp:
        """Build a fresh app in its own directory, seeded with one known resolution.

        ``shadow=None`` leaves the flag variable unset, so the runtime default applies.
        """
        self._app_count += 1
        base = Path(self.temp_dir.name) / f"app{self._app_count}"
        os.environ["ISSUE_MEMORY_HOME"] = str(base / "share")
        os.environ["ISSUE_MEMORY_DB_PATH"] = str(base / "share" / "issue_memory.sqlite3")
        os.environ["ISSUE_MEMORY_STATE_DIR"] = str(base / "state")
        os.environ["ISSUE_MEMORY_BACKUP_DIR"] = str(base / "share" / "backups")
        os.environ["ISSUE_MEMORY_LOG_DIR"] = str(base / "state" / "log")
        os.environ["ISSUE_MEMORY_TELEMETRY_ENABLED"] = "1" if telemetry else "0"
        if shadow is None:
            os.environ.pop("ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW", None)
        else:
            os.environ["ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW"] = "1" if shadow else "0"
        app = IssueMemoryApp()
        app.issue_record_resolution(
            title="Relative sqlite path breaks outside repo root",
            raw_error="FileNotFoundError: references/contractsDatabase.sqlite3",
            canonical_fix=CANONICAL_FIX,
            prevention_rule="No production DB path may depend on cwd.",
            project_scope="global",
            canonical_symptom="sqlite database path fails outside repo root",
            verification_steps="Run from repo root and external cwd.",
            tags="sqlite,path,cwd",
            error_family="sqlite_error",
            root_cause_class="cwd_relative_path_bug",
            command=MATCH_COMMAND,
            file_path=MATCH_FILE_PATH,
            stack_excerpt='File "services/db_loader.py", line 12, in load_db',
            domain="python",
        )
        return app

    @staticmethod
    def _match(app: IssueMemoryApp) -> dict[str, Any]:
        return app.issue_match(
            error_text=MATCH_QUERY,
            command=MATCH_COMMAND,
            file_path=MATCH_FILE_PATH,
            project_scope="global",
            session_id="shadow-a",
            limit=3,
        )

    @staticmethod
    def _abstain(app: IssueMemoryApp) -> dict[str, Any]:
        return app.issue_match(
            error_text=ABSTAIN_QUERY, project_scope="global", session_id="shadow-a", limit=3
        )

    @staticmethod
    def _shadow_rows(app: IssueMemoryApp) -> list[dict[str, Any]]:
        with app.store.managed_connection() as conn:
            rows = conn.execute("SELECT * FROM rl_policy_decisions ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    # (1) flag off -> no row
    def test_flag_off_writes_no_policy_decision(self) -> None:
        app = self._make_app(shadow=False)
        self.assertFalse(app.store.settings.enable_rscb_mc_shadow)
        self._match(app)
        self._abstain(app)
        self.assertEqual(self._shadow_rows(app), [])

    # (1b) the flag is unset -> off by default, no row
    def test_flag_unset_is_off_and_writes_no_policy_decision(self) -> None:
        app = self._make_app(shadow=None)
        self.assertNotIn("ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW", os.environ)
        self.assertFalse(Settings.from_env().enable_rscb_mc_shadow)
        self.assertFalse(app.store.settings.enable_rscb_mc_shadow)
        self._match(app)
        self.assertEqual(self._shadow_rows(app), [])

    # (1c) only an explicit truthy value enables the shadow
    def test_flag_spellings_enable_only_on_explicit_truthy_value(self) -> None:
        self._make_app(shadow=None)  # gives Settings.from_env() its scratch directories
        cases = {
            "1": True,
            "true": True,
            "yes": True,
            "on": True,
            " TRUE ": True,
            "On": True,
            "": False,
            " ": False,
            "0": False,
            "false": False,
            "no": False,
            "off": False,
            "disabled": False,
            "none": False,
            "garbage": False,
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                os.environ["ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW"] = raw
                self.assertIs(Settings.from_env().enable_rscb_mc_shadow, expected)

    # (2) flag on -> exactly one row per logged match, linked to the event
    def test_flag_on_writes_one_linked_row_per_logged_match(self) -> None:
        from codex_issue_memory.rl.actions import available_default_actions
        from codex_issue_memory.rl_shadow import RSCB_MC_SHADOW_POLICY_NAME

        app = self._make_app(shadow=True)
        self.assertTrue(app.store.settings.enable_rscb_mc_shadow)
        first = self._match(app)
        second = self._abstain(app)
        self.assertEqual(first["decision"]["status"], "match")
        self.assertEqual(second["decision"]["status"], "abstain")
        rows = self._shadow_rows(app)
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            [row["retrieval_event_id"] for row in rows],
            [first["retrieval_event_id"], second["retrieval_event_id"]],
        )
        for row in rows:
            self.assertEqual(row["policy_name"], RSCB_MC_SHADOW_POLICY_NAME)
            self.assertIn(row["selected_action"], available_default_actions())
            self.assertIsNone(row["experiment_run_id"])
            scores = json.loads(row["action_scores_json"])
            self.assertIn(row["selected_action"], scores)
        # The abstain case still saw the full ranked list, not the empty visible list.
        abstain_state = json.loads(rows[1]["state_json"])
        self.assertEqual(abstain_state["baseline_decision_status"], "abstain")
        self.assertGreater(abstain_state["context"]["candidate_count"], 0.0)

    # (3) returned payload identical with the flag on vs off
    def test_returned_payload_identical_flag_on_vs_off(self) -> None:
        off_app = self._make_app(shadow=False)
        on_app = self._make_app(shadow=True)
        for call in (self._match, self._abstain):
            with self.subTest(call=call.__name__):
                self.assertEqual(call(on_app), call(off_app))
        self.assertEqual(len(self._shadow_rows(on_app)), 2)
        self.assertEqual(self._shadow_rows(off_app), [])

    # (4) controller raising -> payload identical, no row, logged
    def test_controller_error_is_isolated_and_logged(self) -> None:
        off_app = self._make_app(shadow=False)
        on_app = self._make_app(shadow=True)
        expected = self._match(off_app)
        with mock.patch.object(
            RiskSensitiveMemoryController, "decide", side_effect=RuntimeError("boom")
        ), self.assertLogs("codex_issue_memory.rl_shadow", level="WARNING") as logs:
            actual = self._match(on_app)
        self.assertEqual(actual, expected)
        self.assertEqual(self._shadow_rows(on_app), [])
        self.assertEqual(len(logs.output), 1)
        self.assertIn("RuntimeError", logs.output[0])

    # (5) insert failing -> payload identical, logged
    def test_insert_failure_is_isolated(self) -> None:
        off_app = self._make_app(shadow=False)
        on_app = self._make_app(shadow=True)
        expected = self._match(off_app)
        with mock.patch.object(
            IssueMemoryStore,
            "insert_rl_policy_decision",
            side_effect=sqlite3.OperationalError("database is locked"),
        ), self.assertLogs("codex_issue_memory.rl_shadow", level="WARNING") as logs:
            actual = self._match(on_app)
        self.assertEqual(actual, expected)
        self.assertEqual(self._shadow_rows(on_app), [])
        self.assertIn("database is locked", logs.output[0])

    # (6) apply_action and the trusted-injection path are never reached
    def test_apply_action_and_trusted_injection_never_called(self) -> None:
        app = self._make_app(shadow=True)
        with mock.patch.object(
            RiskSensitiveMemoryController,
            "apply_action",
            side_effect=AssertionError("apply_action reached"),
        ) as apply_mock, mock.patch.object(
            RiskSensitiveMemoryController,
            "_is_trusted_rl_injection",
            side_effect=AssertionError("trusted injection reached"),
        ) as trusted_mock:
            self._match(app)
            self._abstain(app)
        apply_mock.assert_not_called()
        trusted_mock.assert_not_called()
        self.assertEqual(len(self._shadow_rows(app)), 2)

    # (7) log_event=False, or telemetry off -> no shadow work at all
    def test_unlogged_calls_do_no_shadow_work(self) -> None:
        app = self._make_app(shadow=True)
        profile = build_query_profile(error_text=MATCH_QUERY, project_scope="global")
        with mock.patch.object(
            RiskSensitiveMemoryController, "decide", side_effect=AssertionError("ran")
        ) as decide_mock:
            app.matcher.match_with_decision(profile, log_event=False)
            app.matcher.match(profile)
            app.matcher.search(query=MATCH_QUERY, log_event=False)
        decide_mock.assert_not_called()
        self.assertEqual(self._shadow_rows(app), [])

        no_telemetry = self._make_app(shadow=True, telemetry=False)
        self._match(no_telemetry)
        self.assertEqual(self._shadow_rows(no_telemetry), [])

    # (8) the stored row carries no raw query, path or memory payload text
    def test_stored_row_holds_no_raw_text(self) -> None:
        from codex_issue_memory.rl_shadow import SHADOW_STATE_KEYS

        app = self._make_app(shadow=True)
        self._match(app)
        self._abstain(app)
        rows = self._shadow_rows(app)
        self.assertEqual(len(rows), 2)
        forbidden = (
            MATCH_QUERY,
            "contractsDatabase",
            MATCH_FILE_PATH,
            "db_loader",
            "app.main",
            CANONICAL_FIX,
            "Relative sqlite path",
            ABSTAIN_QUERY,
            "fixture",
        )
        for row in rows:
            blob = row["state_json"] + row["action_scores_json"] + row["selected_action"]
            for text in forbidden:
                self.assertNotIn(text, blob)
            state = json.loads(row["state_json"])
            self.assertLessEqual(set(state), set(SHADOW_STATE_KEYS))
            self.assertTrue(
                all(isinstance(value, float) for value in state["context"].values())
            )
            for candidate_id in state["candidate_ids"]:
                self.assertRegex(candidate_id, r"^(candidate_)?\d+$")

    # (9) pruning removes old shadow rows only
    def test_prune_removes_old_shadow_rows_only(self) -> None:
        from codex_issue_memory.rl_shadow import RSCB_MC_SHADOW_POLICY_NAME

        app = self._make_app(shadow=True)
        self._match(app)
        store = app.store
        recent = store.insert_rl_policy_decision(
            policy_name=RSCB_MC_SHADOW_POLICY_NAME,
            selected_action="abstain",
            state={},
            action_scores={"abstain": 0.0},
            selected_score=0.0,
            risk_estimate=0.0,
        )
        research = store.insert_rl_policy_decision(
            policy_name="full_rscb_mc",
            selected_action="abstain",
            state={},
            action_scores={"abstain": 0.0},
            selected_score=0.0,
            risk_estimate=0.0,
        )
        old_stamp = "2000-01-01T00:00:00+00:00"
        with store.managed_connection() as conn:
            conn.execute(
                "UPDATE rl_policy_decisions SET created_at = ? WHERE id != ?",
                (old_stamp, int(recent["id"])),
            )
        pruned = store.prune_operational_data(telemetry_retention_days=30)
        self.assertEqual(pruned["rl_shadow_decisions_deleted"], 1)
        remaining = {(row["id"], row["policy_name"]) for row in self._shadow_rows(app)}
        self.assertEqual(
            remaining,
            {
                (int(recent["id"]), RSCB_MC_SHADOW_POLICY_NAME),
                (int(research["id"]), "full_rscb_mc"),
            },
        )

    # (10) the runtime parameters equal the paper config exactly
    def test_parameters_constant_equals_paper_config(self) -> None:
        from codex_issue_memory.rl_shadow import RSCB_MC_PARAMETERS

        config_path = REPO_ROOT / "configs" / "rl" / "full_rscb_mc.json"
        self.assertEqual(
            RSCB_MC_PARAMETERS, json.loads(config_path.read_text(encoding="utf-8"))
        )

    # Purity: a decision leaves the policy state (posteriors, RNG) untouched.
    def test_controller_decide_does_not_mutate_policy_state(self) -> None:
        from codex_issue_memory.rl.retrieval_adapter import candidates_to_context
        from codex_issue_memory.rl_shadow import build_shadow_controller

        app = self._make_app(shadow=True)
        profile = build_query_profile(error_text=MATCH_QUERY, project_scope="global")
        ranked = app.matcher.ranked_candidates(profile, project_scope="global", limit=3)
        controller = build_shadow_controller()
        policy = controller.policy
        state_before = copy.deepcopy(
            {k: v for k, v in vars(policy).items() if k != "_rng"}
        )
        rng = getattr(policy, "_rng")
        self.assertIsInstance(rng, random.Random)
        rng_before = rng.getstate()
        context = candidates_to_context(ranked, query_profile=profile)
        first = controller.decide(context, ranked)
        second = controller.decide(context, ranked)
        self.assertEqual(first.action_key, second.action_key)
        self.assertEqual(first.action_scores, second.action_scores)
        self.assertEqual(
            {k: v for k, v in vars(policy).items() if k != "_rng"}, state_before
        )
        self.assertEqual(rng.getstate(), rng_before)


if __name__ == "__main__":
    unittest.main()
