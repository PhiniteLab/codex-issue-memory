from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from codex_issue_memory.storage import IssueMemoryStore


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> IssueMemoryStore:
    base = tmp_path / "issue-memory-rl-logging"
    monkeypatch.setenv("ISSUE_MEMORY_HOME", str(base / "share"))
    monkeypatch.setenv("ISSUE_MEMORY_DB_PATH", str(base / "share" / "issue_memory.sqlite3"))
    monkeypatch.setenv("ISSUE_MEMORY_STATE_DIR", str(base / "state"))
    monkeypatch.setenv("ISSUE_MEMORY_BACKUP_DIR", str(base / "share" / "backups"))
    monkeypatch.setenv("ISSUE_MEMORY_LOG_DIR", str(base / "state" / "log"))
    rl_store = IssueMemoryStore.from_env()
    rl_store.initialize()
    return rl_store


def test_rl_policy_decision_and_reward_components_round_trip(
    store: IssueMemoryStore,
) -> None:
    run = store.create_experiment_run(
        run_name="policy-replay",
        config={"policy": "epsilon_greedy", "epsilon": 0.1},
        seed=1337,
        git_commit="abc1234",
    )

    decision = store.insert_rl_policy_decision(
        experiment_run_id=int(run["id"]),
        policy_name="epsilon_greedy",
        selected_action="reuse_memory",
        state={"candidate_count": 3, "risk": "low"},
        action_scores={"reuse_memory": 0.82, "abstain": 0.12},
        selected_score=0.82,
        risk_estimate=0.08,
    )
    reward = store.insert_rl_reward_components(
        policy_decision_id=int(decision["id"]),
        feedback_type="fix_verified",
        total_reward=1.25,
        verified_fix_reward=1.0,
        accepted_reward=0.3,
        latency_penalty=-0.05,
    )

    assert decision["experiment_run_id"] == run["id"]
    assert decision["policy_name"] == "epsilon_greedy"
    assert decision["state"] == {"candidate_count": 3, "risk": "low"}
    assert decision["action_scores"] == {"abstain": 0.12, "reuse_memory": 0.82}
    assert decision["selected_score"] == pytest.approx(0.82)
    assert reward["policy_decision_id"] == decision["id"]
    assert reward["feedback_type"] == "fix_verified"
    assert reward["total_reward"] == pytest.approx(1.25)


def test_experiment_run_metrics_and_comparison_results_round_trip(
    store: IssueMemoryStore,
) -> None:
    run = store.create_experiment_run(
        run_name="algorithm-comparison",
        config={"horizon": 50, "methods": ["ucb1", "oracle"]},
        seed=7,
    )

    store.insert_experiment_metric(
        experiment_run_id=int(run["id"]),
        metric_name="average_reward",
        metric_value=0.64,
        split_name="validation",
        method_name="ucb1",
        seed=7,
        ci_low=0.58,
        ci_high=0.70,
    )
    store.insert_experiment_metric(
        experiment_run_id=int(run["id"]),
        metric_name="false_positive_rate",
        metric_value=0.04,
        split_name="validation",
        method_name="ucb1",
        seed=7,
    )
    comparison = store.insert_algorithm_comparison_result(
        experiment_run_id=int(run["id"]),
        method_name="ucb1",
        seed=7,
        average_reward=0.64,
        cumulative_reward=32.0,
        false_positive_rate=0.04,
        correct_abstention_rate=0.91,
        verified_reuse_rate=0.53,
        regret_proxy_vs_oracle=0.12,
        risk_adjusted_utility=0.60,
    )
    completed = store.complete_experiment_run(int(run["id"]))

    metrics = store.get_experiment_metrics(
        int(run["id"]), method_name="ucb1", split_name="validation"
    )
    comparisons = store.get_algorithm_comparison_results(
        int(run["id"]), method_name="ucb1"
    )

    assert completed["status"] == "completed"
    assert completed["completed_at"] is not None
    assert [metric["metric_name"] for metric in metrics] == [
        "average_reward",
        "false_positive_rate",
    ]
    assert metrics[0]["ci_low"] == pytest.approx(0.58)
    assert comparison["risk_adjusted_utility"] == pytest.approx(0.60)
    assert comparisons == [comparison]


def test_rl_logging_foreign_keys_are_enforced(store: IssueMemoryStore) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        store.insert_rl_reward_components(
            policy_decision_id=999,
            feedback_type="fix_verified",
            total_reward=1.0,
        )

    with pytest.raises(sqlite3.IntegrityError):
        store.insert_experiment_metric(
            experiment_run_id=999,
            metric_name="average_reward",
            metric_value=0.5,
        )
