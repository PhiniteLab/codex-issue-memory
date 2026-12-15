CREATE TABLE IF NOT EXISTS experiment_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_name TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    git_commit TEXT,
    seed INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    status TEXT NOT NULL DEFAULT 'running'
        CHECK(status IN ('running', 'completed', 'failed', 'cancelled'))
);

CREATE INDEX IF NOT EXISTS idx_experiment_runs_status_started
    ON experiment_runs(status, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_experiment_runs_name_seed
    ON experiment_runs(run_name, seed);

CREATE TABLE IF NOT EXISTS rl_policy_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    retrieval_event_id INTEGER,
    experiment_run_id INTEGER,
    policy_name TEXT NOT NULL,
    selected_action TEXT NOT NULL,
    state_json TEXT NOT NULL DEFAULT '{}',
    action_scores_json TEXT NOT NULL DEFAULT '{}',
    selected_score REAL NOT NULL,
    risk_estimate REAL NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(retrieval_event_id) REFERENCES retrieval_events(id) ON DELETE SET NULL,
    FOREIGN KEY(experiment_run_id) REFERENCES experiment_runs(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_rl_policy_decisions_retrieval_event
    ON rl_policy_decisions(retrieval_event_id);
CREATE INDEX IF NOT EXISTS idx_rl_policy_decisions_experiment_run
    ON rl_policy_decisions(experiment_run_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_rl_policy_decisions_policy
    ON rl_policy_decisions(policy_name, created_at DESC);

CREATE TABLE IF NOT EXISTS rl_reward_components (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_decision_id INTEGER NOT NULL,
    feedback_type TEXT NOT NULL,
    total_reward REAL NOT NULL,
    verified_fix_reward REAL NOT NULL DEFAULT 0.0,
    accepted_reward REAL NOT NULL DEFAULT 0.0,
    correct_abstain_reward REAL NOT NULL DEFAULT 0.0,
    false_positive_penalty REAL NOT NULL DEFAULT 0.0,
    rejected_penalty REAL NOT NULL DEFAULT 0.0,
    latency_penalty REAL NOT NULL DEFAULT 0.0,
    token_penalty REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL,
    FOREIGN KEY(policy_decision_id) REFERENCES rl_policy_decisions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_rl_reward_components_decision
    ON rl_reward_components(policy_decision_id);
CREATE INDEX IF NOT EXISTS idx_rl_reward_components_feedback_type
    ON rl_reward_components(feedback_type, created_at DESC);

CREATE TABLE IF NOT EXISTS experiment_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_run_id INTEGER NOT NULL,
    metric_name TEXT NOT NULL,
    metric_value REAL NOT NULL,
    split_name TEXT NOT NULL DEFAULT '',
    method_name TEXT NOT NULL DEFAULT '',
    seed INTEGER,
    ci_low REAL,
    ci_high REAL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(experiment_run_id) REFERENCES experiment_runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_experiment_metrics_run
    ON experiment_metrics(experiment_run_id, metric_name, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_experiment_metrics_method
    ON experiment_metrics(method_name, split_name, metric_name);

CREATE TABLE IF NOT EXISTS algorithm_comparison_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_run_id INTEGER NOT NULL,
    method_name TEXT NOT NULL,
    seed INTEGER NOT NULL,
    average_reward REAL NOT NULL,
    cumulative_reward REAL NOT NULL,
    false_positive_rate REAL NOT NULL,
    correct_abstention_rate REAL NOT NULL,
    verified_reuse_rate REAL NOT NULL,
    regret_proxy_vs_oracle REAL NOT NULL,
    risk_adjusted_utility REAL NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(experiment_run_id) REFERENCES experiment_runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_algorithm_comparison_run
    ON algorithm_comparison_results(experiment_run_id, method_name, seed);
CREATE INDEX IF NOT EXISTS idx_algorithm_comparison_method
    ON algorithm_comparison_results(method_name, seed);

INSERT OR REPLACE INTO app_metadata(key, value, updated_at)
VALUES ('rl_storage_logging', 'enabled', strftime('%Y-%m-%dT%H:%M:%SZ', 'now'));
