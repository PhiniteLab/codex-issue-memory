#!/usr/bin/env python3
"""Main deterministic algorithm-comparison experiment for paper replay.

This script compares lexical, static, bandit, contextual, risk-sensitive, and
oracle policies on the paper feedback replay.  It uses only local repository
helpers, does not call a network or an LLM, and keeps the package/import root as
``codex_issue_memory``.

The replay is an offline proxy.  When a policy selects an action different from
what was originally logged, the script derives a conservative action-conditional
feedback label from replay metadata such as ``expected_decision``,
``is_false_positive``, and ``is_verified_fix``.  This is deterministic and useful
for table generation, but it is not a counterfactual guarantee of live outcomes.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from codex_issue_memory.evaluation.io import ensure_dir, write_csv, write_json  # noqa: E402
from codex_issue_memory.evaluation.metrics import (  # noqa: E402
    abstention_rate,
    accepted_rate,
    average_reward,
    correct_abstention_rate,
    cumulative_reward,
    false_positive_rate,
    mean_latency_ms,
    mean_token_cost,
    regret_proxy_vs_oracle,
    risk_adjusted_utility,
    verified_reuse_rate,
    wrong_abstention_rate,
)
from codex_issue_memory.evaluation.statistics import (  # noqa: E402
    aggregate_seed_metrics,
    format_mean_ci,
    paired_bootstrap_diff_ci,
)
from codex_issue_memory.rl.actions import get_action_metadata, validate_action  # noqa: E402
from codex_issue_memory.rl.comparison import build_policy_by_name  # noqa: E402
from codex_issue_memory.rl.off_policy_eval import OFFLINE_LIMITATION_NOTE  # noqa: E402
from codex_issue_memory.rl.policies import StaticPolicy  # noqa: E402
from codex_issue_memory.rl.replay import load_replay_events  # noqa: E402
from codex_issue_memory.rl.rewards import compute_reward, default_reward_config  # noqa: E402
from codex_issue_memory.rl.types import PolicyDecision, RewardComponents, RewardConfig, RLContext  # noqa: E402

METHODS: tuple[str, ...] = (
    "lexical_only",
    "static_hybrid",
    "static_hybrid_with_abstention",
    "epsilon_greedy",
    "ucb1",
    "thompson",
    "linucb",
    "risk_sensitive_thompson",
    "full_rscb_mc",
    "oracle_upper_bound",
)

METRICS: tuple[str, ...] = (
    "average_reward",
    "cumulative_reward",
    "success_count",
    "success_rate",
    "failure_count",
    "regret_proxy_vs_oracle",
    "risk_adjusted_utility",
    "verified_fix_count",
    "verified_reuse_rate",
    "accepted_count",
    "accepted_rate",
    "false_positive_count",
    "false_positive_rate",
    "abstention_count",
    "abstention_rate",
    "safe_abstention_count",
    "safe_abstention_rate",
    "correct_abstention_count",
    "correct_abstention_rate",
    "wrong_abstention_count",
    "wrong_abstention_rate",
    "mean_latency_ms",
    "mean_token_cost",
)

RESULT_FIELDS: tuple[str, ...] = ("method", *METRICS, "oracle_gap", "notes")
BY_SEED_FIELDS: tuple[str, ...] = ("method", "seed", *METRICS, "episode_count")
CI_FIELDS: tuple[str, ...] = (
    "method",
    "metric",
    "n",
    "mean",
    "ci_low",
    "ci_high",
    "mean_ci",
    "confidence",
    "n_resamples",
)

DEFAULT_SEEDS: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9)
CONFIDENCE = 0.95
BOOTSTRAP_RESAMPLES = 1000
INJECTION_ACTIONS: frozenset[str] = frozenset(
    {"top1_resolution", "top3_summary", "high_precision_retrieval", "high_recall_retrieval"}
)
NON_INJECTION_ACTIONS: frozenset[str] = frozenset({"abstain", "ask_feedback", "no_memory"})


class ReplayPolicy(Protocol):
    policy_name: str

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        ...

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        ...

    def reset(self, seed: int | None = None) -> None:
        ...

    def to_dict(self) -> dict[str, Any]:
        ...


@dataclass(frozen=True, slots=True)
class ReplayEpisode:
    event_id: str
    policy_name: str
    seed: int
    selected_action: str
    logged_action: str
    feedback_type: str
    derived_feedback_type: str
    expected_decision: str
    latency_ms: float
    token_cost: float
    total_reward: float
    is_verified_fix: bool
    is_accepted: bool
    is_false_positive: bool
    is_abstention: bool
    is_safe_abstention: bool
    is_correct_abstention: bool
    is_wrong_abstention: bool
    decision_reason: str
    decision_score: float

    def to_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "policy_name": self.policy_name,
            "seed": self.seed,
            "selected_action": self.selected_action,
            "logged_action": self.logged_action,
            "feedback_type": self.feedback_type,
            "derived_feedback_type": self.derived_feedback_type,
            "expected_decision": self.expected_decision,
            "latency_ms": self.latency_ms,
            "token_cost": self.token_cost,
            "total_reward": self.total_reward,
            "is_verified_fix": self.is_verified_fix,
            "is_accepted": self.is_accepted,
            "is_false_positive": self.is_false_positive,
            "is_abstention": self.is_abstention,
            "is_safe_abstention": self.is_safe_abstention,
            "is_correct_abstention": self.is_correct_abstention,
            "is_wrong_abstention": self.is_wrong_abstention,
            "decision_reason": self.decision_reason,
            "decision_score": self.decision_score,
        }


class LexicalOnlyPolicy:
    """Deterministic lexical baseline: reuse the top candidate without abstention."""

    policy_name = "lexical_only"

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        available = _validated_actions(available_actions)
        selected = "top1_resolution" if "top1_resolution" in available else available[0]
        scores = {action: 0.0 for action in available}
        for action in available:
            if action == "top1_resolution":
                scores[action] = float(context.top1_score)
            elif action in INJECTION_ACTIONS:
                scores[action] = max(float(context.top2_score), 0.0)
        return PolicyDecision(
            action_key=selected,
            context=context,
            score=float(scores[selected]),
            reason="lexical-top1-no-abstention",
            metadata={"policy_name": self.policy_name, "action_scores": scores, "risk_estimate": 0.0},
        )

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        return None

    def reset(self, seed: int | None = None) -> None:
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"policy_name": self.policy_name}


class StaticHybridPolicy:
    """Static hybrid baseline: deterministic top-1 reuse with hybrid evidence."""

    policy_name = "static_hybrid"

    def __init__(self) -> None:
        self._inner = StaticPolicy(priority_order=["top1_resolution", "high_precision_retrieval", "top3_summary", "abstain"])

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        decision = self._inner.select_action(context, available_actions)
        metadata = dict(decision.metadata)
        metadata["policy_name"] = self.policy_name
        return PolicyDecision(
            action_key=decision.action_key,
            context=decision.context,
            score=decision.score,
            reason="static-hybrid-top1",
            metadata=metadata,
        )

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        return None

    def reset(self, seed: int | None = None) -> None:
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"policy_name": self.policy_name}


class OracleUpperBoundReplayPolicy:
    """Offline replay upper-bound that maximizes derived reward per event.

    This policy is deliberately local to the experiment script because it reads
    feedback metadata that is unavailable in production.  It is an optimistic
    replay bound, not a deployable memory-control strategy.
    """

    policy_name = "oracle_upper_bound"

    def __init__(self, reward_config: RewardConfig) -> None:
        self.reward_config = reward_config

    def select_action(self, context: RLContext, available_actions: list[str]) -> PolicyDecision:
        return self.select_action_with_metadata(context, available_actions, {})

    def select_action_with_metadata(
        self,
        context: RLContext,
        available_actions: list[str],
        metadata: dict[str, Any],
    ) -> PolicyDecision:
        available = _validated_actions(available_actions)
        action_scores: dict[str, float] = {}
        for action in available:
            derived = derive_feedback_type(action, metadata)
            reward = compute_reward(
                derived,
                latency_cost=_latency_for_action(action, metadata),
                token_cost=_token_cost_for_action(action, metadata),
                config=self.reward_config,
            )
            action_scores[action] = float(reward.total_reward)
        selected = max(available, key=lambda action: (action_scores[action], -available.index(action)))
        return PolicyDecision(
            action_key=selected,
            context=context,
            score=action_scores[selected],
            reason="oracle-derived-reward-upper-bound",
            metadata={
                "policy_name": self.policy_name,
                "action_scores": action_scores,
                "production_guard": "offline benchmark only; uses replay feedback metadata",
            },
        )

    def update(self, decision: PolicyDecision, reward: RewardComponents) -> None:
        return None

    def reset(self, seed: int | None = None) -> None:
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"policy_name": self.policy_name, "experiment_mode": True}


def _safe_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float, str)):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _safe_bool(value: object) -> bool:
    return bool(value) if isinstance(value, bool) else False


def _round_metric(value: float) -> float:
    return round(float(value), 6)


def _validated_actions(available_actions: Sequence[str]) -> list[str]:
    validated: list[str] = []
    for action in available_actions:
        action_key = str(action)
        validate_action(action_key)
        if action_key not in validated:
            validated.append(action_key)
    if not validated:
        raise ValueError("available_actions must contain at least one valid action")
    return validated


def parse_seeds(raw: str | Sequence[int] | None) -> list[int]:
    if raw is None:
        return list(DEFAULT_SEEDS)
    if not isinstance(raw, str):
        return [int(seed) for seed in raw]
    seeds = [int(part.strip()) for part in raw.split(",") if part.strip()]
    return seeds or list(DEFAULT_SEEDS)


METHOD_CONFIG_OBJECT_KEYS = ("policy_parameters", "reward_parameters")


def load_json_config(path: str | Path | None) -> dict[str, Any]:
    """Load one JSON config object; ``None`` means "no config", a missing file is an error.

    A file that is not valid JSON, or whose top level is not an object, is an error too: it
    used to be read as ``{}``, and the step then ran on built-in defaults with exit code 0.
    """

    if path is None:
        return {}
    config_path = Path(path)
    if not config_path.is_file():
        raise FileNotFoundError(
            f"config file not found: {config_path.resolve()} (working directory: {Path.cwd()}); "
            "pass an existing path or run from the repository root"
        )
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"config file is not valid JSON: {config_path.resolve()}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"config file is not a JSON object: {config_path.resolve()}")
    return payload


def _check_method_config(path: Path, config: Mapping[str, Any]) -> None:
    """A method config names its own method (the file stem) and carries its two parameter objects."""
    name = config.get("method_name")
    if name != path.stem:
        raise ValueError(
            f"method config {path.resolve()} has method_name {name!r}, expected {path.stem!r} "
            "(the file name); two files for one method are not allowed"
        )
    for key in METHOD_CONFIG_OBJECT_KEYS:
        if not isinstance(config.get(key), dict):
            raise ValueError(f"method config {path.resolve()} has no {key!r} object")


def load_method_configs(config_dir: str | Path) -> dict[str, dict[str, Any]]:
    directory = Path(config_dir)
    if not directory.is_dir():
        raise FileNotFoundError(
            f"config directory not found: {directory.resolve()} (working directory: {Path.cwd()}); "
            "pass --config-dir or run from the repository root"
        )
    paths = sorted(directory.glob("*.json"))
    if not paths:
        raise FileNotFoundError(f"config directory has no *.json files: {directory.resolve()}")
    configs: dict[str, dict[str, Any]] = {}
    for path in paths:
        config = load_json_config(path)
        _check_method_config(path, config)
        configs[path.stem] = config
    if "reward_default" in configs:
        default_config = configs["reward_default"]
        for method in ("lexical_only", "static_hybrid", "static_hybrid_with_abstention"):
            configs.setdefault(method, default_config)
    return configs


def require_method_configs(
    configs: Mapping[str, Mapping[str, Any]], methods: Sequence[str], config_dir: str | Path
) -> None:
    """Raise when a requested method has no config (``oracle_upper_bound`` runs on ``reward_default``)."""
    needed = ["reward_default" if m == "oracle_upper_bound" else m for m in methods]
    missing = [m for m in needed if m not in configs]
    if missing:
        raise FileNotFoundError(
            f"no config for method(s) {', '.join(missing)} in {Path(config_dir).resolve()}; "
            "expected <method>.json (or reward_default.json for the static baselines and the oracle)"
        )


def reward_config_from_method_config(config: Mapping[str, Any]) -> RewardConfig:
    raw_params = config.get("reward_parameters")
    params = raw_params if isinstance(raw_params, Mapping) else {}
    defaults = default_reward_config()
    return RewardConfig(
        alpha=_safe_float(params.get("alpha"), defaults.alpha),
        beta=_safe_float(params.get("beta"), defaults.beta),
        kappa=_safe_float(params.get("kappa"), defaults.kappa),
        gamma=_safe_float(params.get("gamma"), defaults.gamma),
        delta=_safe_float(params.get("delta"), defaults.delta),
        eta=_safe_float(params.get("eta", params.get("eta_latency")), defaults.eta),
        lambda_token=_safe_float(params.get("lambda_token", params.get("lambda")), defaults.lambda_token),
    )


def build_experiment_policy(method: str, config: Mapping[str, Any], seed: int) -> ReplayPolicy:
    if method == "lexical_only":
        return LexicalOnlyPolicy()
    if method == "static_hybrid":
        return StaticHybridPolicy()
    if method == "oracle_upper_bound":
        return OracleUpperBoundReplayPolicy(reward_config_from_method_config(config))
    mapped = "static_abstention" if method == "static_hybrid_with_abstention" else method
    policy = build_policy_by_name(mapped, config, seed)
    setattr(policy, "policy_name", method)
    return policy  # type: ignore[return-value]


def _event_mapping(event: Mapping[str, Any]) -> Mapping[str, Any]:
    metadata = event.get("metadata")
    if isinstance(metadata, Mapping):
        return metadata
    return event


def _expected_decision(event: Mapping[str, Any]) -> str:
    metadata = _event_mapping(event)
    expected = str(metadata.get("expected_decision", event.get("expected_decision", "")))
    if expected:
        return expected
    feedback = str(event.get("feedback_type", metadata.get("feedback_type", "")))
    if feedback == "correct_abstain":
        return "abstain"
    return "match"


def _is_injection(action_key: str) -> bool:
    if action_key in INJECTION_ACTIONS:
        return True
    metadata = get_action_metadata(action_key)
    return _safe_bool(metadata.get("is_memory_injection"))


def _is_non_injection(action_key: str) -> bool:
    return not _is_injection(action_key) or action_key in NON_INJECTION_ACTIONS


def derive_feedback_type(action_key: str, event: Mapping[str, Any]) -> str:
    """Derive a deterministic action-conditioned replay label from metadata."""
    metadata = _event_mapping(event)
    logged_feedback = str(event.get("feedback_type", metadata.get("feedback_type", "implicit_ignore")))
    expected = _expected_decision(event)
    logged_false_positive = _safe_bool(metadata.get("is_false_positive")) or logged_feedback == "false_positive"
    logged_verified = _safe_bool(metadata.get("is_verified_fix")) or logged_feedback == "fix_verified"
    logged_accepted = logged_feedback in {"fix_verified", "candidate_accepted"}

    if _is_non_injection(action_key):
        if expected == "abstain" or logged_feedback == "correct_abstain" or logged_false_positive:
            return "correct_abstain"
        return "wrong_abstain"

    if expected == "abstain" or logged_feedback == "correct_abstain" or logged_false_positive:
        return "false_positive"
    if logged_verified:
        return "fix_verified"
    if logged_accepted:
        return "candidate_accepted"
    if logged_feedback in {"candidate_rejected", "wrong_abstain"}:
        return "candidate_rejected"
    return "implicit_ignore"


def _select_action(policy: ReplayPolicy, context: RLContext, actions: list[str], metadata: Mapping[str, Any]) -> PolicyDecision:
    with_metadata = getattr(policy, "select_action_with_metadata", None)
    if callable(with_metadata):
        decision = with_metadata(context, actions, dict(metadata))
    else:
        decision = policy.select_action(context, actions)
    if not isinstance(decision, PolicyDecision):
        raise TypeError("policy must return PolicyDecision")
    validate_action(decision.action_key)
    if decision.action_key not in actions:
        raise ValueError(f"policy selected unavailable action {decision.action_key!r}")
    return decision


def _latency_for_action(action_key: str, event: Mapping[str, Any]) -> float:
    metadata = get_action_metadata(action_key)
    default_latency = _safe_float(event.get("latency_ms"), 0.0)
    return _safe_float(metadata.get("expected_latency_cost"), default_latency)


def _token_cost_for_action(action_key: str, event: Mapping[str, Any]) -> float:
    metadata = get_action_metadata(action_key)
    default_cost = _safe_float(event.get("token_cost"), 0.0)
    return _safe_float(metadata.get("expected_token_cost"), default_cost)


def replay_algorithm(
    method: str,
    events: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any],
    *,
    seed: int,
) -> dict[str, Any]:
    policy = build_experiment_policy(method, config, seed)
    if hasattr(policy, "reset"):
        policy.reset(seed)
    reward_config = reward_config_from_method_config(config)
    episodes: list[ReplayEpisode] = []

    for index, event in enumerate(events):
        raw_context = event.get("context")
        context = raw_context if isinstance(raw_context, RLContext) else RLContext.from_dict({})
        raw_actions = event.get("available_actions", [])
        if not isinstance(raw_actions, Sequence) or isinstance(raw_actions, (str, bytes)):
            raw_actions = []
        actions = _validated_actions([str(action) for action in raw_actions])
        metadata = dict(_event_mapping(event))
        if "gold_memory_id" not in metadata and event.get("gold_memory_id") is not None:
            metadata["gold_memory_id"] = event.get("gold_memory_id")
        if "expected_decision" not in metadata and event.get("expected_decision") is not None:
            metadata["expected_decision"] = event.get("expected_decision")
        decision = _select_action(policy, context, actions, metadata)
        selected_action = decision.action_key
        derived_feedback = derive_feedback_type(selected_action, event)
        latency_ms = _latency_for_action(selected_action, event)
        token_cost = _token_cost_for_action(selected_action, event)
        reward = compute_reward(
            derived_feedback,
            latency_cost=latency_ms,
            token_cost=token_cost,
            config=reward_config,
        )
        policy.update(decision, reward)
        is_abstention = _is_non_injection(selected_action)
        expected_decision = _expected_decision(event)
        is_safe_abstention = is_abstention and derived_feedback == "correct_abstain"
        is_correct_abstention = is_safe_abstention and expected_decision == "abstain"
        is_wrong_abstention = is_abstention and derived_feedback == "wrong_abstain"
        episodes.append(
            ReplayEpisode(
                event_id=str(event.get("event_id", f"event_{index:05d}")),
                policy_name=method,
                seed=int(seed),
                selected_action=selected_action,
                logged_action=str(event.get("logged_action", metadata.get("logged_action", ""))),
                feedback_type=str(event.get("feedback_type", metadata.get("feedback_type", "implicit_ignore"))),
                derived_feedback_type=derived_feedback,
                expected_decision=expected_decision,
                latency_ms=latency_ms,
                token_cost=token_cost,
                total_reward=float(reward.total_reward),
                is_verified_fix=derived_feedback == "fix_verified",
                is_accepted=derived_feedback in {"fix_verified", "candidate_accepted"},
                is_false_positive=derived_feedback == "false_positive",
                is_abstention=is_abstention,
                is_safe_abstention=is_safe_abstention,
                is_correct_abstention=is_correct_abstention,
                is_wrong_abstention=is_wrong_abstention,
                decision_reason=decision.reason,
                decision_score=float(decision.selected_score),
            )
        )

    metrics = compute_episode_metrics(episodes)
    return {
        "policy_name": method,
        "seed": int(seed),
        "episode_count": len(episodes),
        "episodes": [episode.to_dict() for episode in episodes],
        "metrics": metrics,
        "policy_state": policy.to_dict(),
        "offline_limitation": OFFLINE_LIMITATION_NOTE,
    }


def compute_episode_metrics(episodes: Sequence[ReplayEpisode]) -> dict[str, float]:
    rewards = [episode.total_reward for episode in episodes]
    false_positive_flags = [episode.is_false_positive for episode in episodes]
    abstained_flags = [episode.is_abstention for episode in episodes]
    should_abstain_flags = [episode.expected_decision == "abstain" for episode in episodes]
    should_answer_flags = [episode.expected_decision != "abstain" for episode in episodes]
    success_flags = [episode.is_accepted or episode.is_safe_abstention for episode in episodes]
    success_count = float(sum(1 for flag in success_flags if flag))
    episode_count = float(len(episodes))
    metrics = {
        "average_reward": average_reward(rewards),
        "cumulative_reward": cumulative_reward(rewards),
        "success_count": success_count,
        "success_rate": success_count / episode_count if episode_count else 0.0,
        "failure_count": episode_count - success_count,
        "regret_proxy_vs_oracle": 0.0,
        "risk_adjusted_utility": risk_adjusted_utility(
            rewards,
            false_positive_flags,
            [episode.token_cost for episode in episodes],
        ),
        "verified_fix_count": float(sum(1 for episode in episodes if episode.is_verified_fix)),
        "verified_reuse_rate": verified_reuse_rate([episode.is_verified_fix for episode in episodes]),
        "accepted_count": float(sum(1 for episode in episodes if episode.is_accepted)),
        "accepted_rate": accepted_rate([episode.is_accepted for episode in episodes]),
        "false_positive_count": float(sum(1 for episode in episodes if episode.is_false_positive)),
        "false_positive_rate": false_positive_rate(false_positive_flags),
        "abstention_count": float(sum(1 for episode in episodes if episode.is_abstention)),
        "abstention_rate": abstention_rate(abstained_flags),
        "safe_abstention_count": float(sum(1 for episode in episodes if episode.is_safe_abstention)),
        "safe_abstention_rate": false_positive_rate([episode.is_safe_abstention for episode in episodes]),
        "correct_abstention_count": float(sum(1 for episode in episodes if episode.is_correct_abstention)),
        "correct_abstention_rate": correct_abstention_rate(abstained_flags, should_abstain_flags),
        "wrong_abstention_count": float(sum(1 for episode in episodes if episode.is_wrong_abstention)),
        "wrong_abstention_rate": wrong_abstention_rate(abstained_flags, should_answer_flags),
        "mean_latency_ms": mean_latency_ms([episode.latency_ms for episode in episodes]),
        "mean_token_cost": mean_token_cost([episode.token_cost for episode in episodes]),
    }
    return {key: float(value) for key, value in metrics.items()}


def evaluate_algorithm_comparison(
    data_dir: str | Path,
    config_dir: str | Path = "configs/rl",
    *,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    methods: Sequence[str] = METHODS,
) -> dict[str, Any]:
    replay_path = Path(data_dir) / "feedback_replay.jsonl"
    if not replay_path.exists():
        raise FileNotFoundError(f"feedback replay not found: {replay_path}")
    events = load_replay_events(replay_path)
    configs = load_method_configs(config_dir)
    default_config = configs.get("reward_default", {})
    seed_list = [int(seed) for seed in seeds] or list(DEFAULT_SEEDS)
    method_list = [str(method) for method in methods]
    require_method_configs(configs, method_list, config_dir)

    by_method: dict[str, list[dict[str, Any]]] = {method: [] for method in method_list}
    for seed in seed_list:
        per_seed_results: dict[str, dict[str, Any]] = {}
        for method in method_list:
            config = configs.get(method, default_config)
            result = replay_algorithm(method, events, config, seed=seed)
            per_seed_results[method] = result
        oracle_metrics = per_seed_results.get("oracle_upper_bound", {}).get("metrics", {})
        oracle_reward = _safe_float(oracle_metrics.get("cumulative_reward") if isinstance(oracle_metrics, Mapping) else None)
        for method, result in per_seed_results.items():
            metrics = result.get("metrics")
            if isinstance(metrics, dict):
                metrics["regret_proxy_vs_oracle"] = regret_proxy_vs_oracle(metrics.get("cumulative_reward", 0.0), oracle_reward)
                metrics["risk_adjusted_utility"] = risk_adjusted_utility(
                    metrics.get("average_reward", 0.0),
                    metrics.get("false_positive_rate", 0.0),
                    metrics.get("mean_token_cost", 0.0),
                )
            by_method[method].append(result)

    by_seed_rows = _build_by_seed_rows(by_method)
    ci_rows, summaries = _build_ci_rows(by_method)
    result_rows = _build_result_rows(summaries)
    diagnostics = _build_diagnostics(by_method, summaries)
    return {
        "methods": method_list,
        "seeds": seed_list,
        "episode_count": len(events),
        "by_method": by_method,
        "by_seed_rows": by_seed_rows,
        "ci_rows": ci_rows,
        "results": result_rows,
        "summaries": summaries,
        "diagnostics": diagnostics,
        "offline_limitation": OFFLINE_LIMITATION_NOTE,
    }


def _build_by_seed_rows(by_method: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for method in METHODS:
        for result in by_method.get(method, []):
            metrics = result.get("metrics", {})
            metric_map = metrics if isinstance(metrics, Mapping) else {}
            row: dict[str, object] = {
                "method": method,
                "seed": int(_safe_float(result.get("seed"), 0.0)),
                "episode_count": int(_safe_float(result.get("episode_count"), 0.0)),
            }
            for metric in METRICS:
                row[metric] = _round_metric(_safe_float(metric_map.get(metric)))
            rows.append(row)
    return rows


def _build_ci_rows(
    by_method: Mapping[str, Sequence[Mapping[str, Any]]],
) -> tuple[list[dict[str, object]], dict[str, dict[str, Any]]]:
    rows: list[dict[str, object]] = []
    summaries: dict[str, dict[str, Any]] = {}
    for method_index, method in enumerate(METHODS):
        seed_metrics: list[Mapping[str, float]] = []
        for result in by_method.get(method, []):
            metrics = result.get("metrics", {})
            if isinstance(metrics, Mapping):
                seed_metrics.append({metric: _safe_float(metrics.get(metric)) for metric in METRICS})
        method_summaries = aggregate_seed_metrics(
            seed_metrics,
            metric_names=METRICS,
            n_resamples=BOOTSTRAP_RESAMPLES,
            confidence=CONFIDENCE,
            seed=10_000 + method_index * 100,
        )
        summaries[method] = method_summaries
        for metric in METRICS:
            summary = method_summaries[metric]
            rows.append(
                {
                    "method": method,
                    "metric": metric,
                    "n": int(summary["n"]),
                    "mean": _round_metric(float(summary["mean"])),
                    "ci_low": _round_metric(float(summary["ci_low"])),
                    "ci_high": _round_metric(float(summary["ci_high"])),
                    "mean_ci": format_mean_ci(float(summary["mean"]), float(summary["ci_low"]), float(summary["ci_high"]), precision=3),
                    "confidence": CONFIDENCE,
                    "n_resamples": BOOTSTRAP_RESAMPLES,
                }
            )
    return rows, summaries


def _summary_value(
    summaries: Mapping[str, Mapping[str, Mapping[str, float]]],
    method: str,
    metric: str,
    field: str = "mean",
) -> float:
    return _safe_float(summaries.get(method, {}).get(metric, {}).get(field))


def _build_result_rows(summaries: Mapping[str, Mapping[str, Mapping[str, float]]]) -> list[dict[str, object]]:
    oracle_cumulative = _summary_value(summaries, "oracle_upper_bound", "cumulative_reward")
    rows: list[dict[str, object]] = []
    for method in METHODS:
        row: dict[str, object] = {"method": method}
        for metric in METRICS:
            summary = summaries[method][metric]
            row[metric] = format_mean_ci(float(summary["mean"]), float(summary["ci_low"]), float(summary["ci_high"]), precision=3)
        row["oracle_gap"] = _round_metric(oracle_cumulative - _summary_value(summaries, method, "cumulative_reward"))
        row["notes"] = "mean ± 95% CI over deterministic seeds"
        rows.append(row)
    return rows


def _paired_diff(
    by_method: Mapping[str, Sequence[Mapping[str, Any]]],
    method_a: str,
    method_b: str,
    metric: str,
) -> dict[str, float]:
    values_a = [_safe_float(result.get("metrics", {}).get(metric)) for result in by_method.get(method_a, []) if isinstance(result.get("metrics"), Mapping)]
    values_b = [_safe_float(result.get("metrics", {}).get(metric)) for result in by_method.get(method_b, []) if isinstance(result.get("metrics"), Mapping)]
    n = min(len(values_a), len(values_b))
    if n == 0:
        return {"mean": math.nan, "ci_low": math.nan, "ci_high": math.nan}
    mean, low, high = paired_bootstrap_diff_ci(values_a[:n], values_b[:n], BOOTSTRAP_RESAMPLES, CONFIDENCE, seed=23_017)
    return {"mean": float(mean), "ci_low": float(low), "ci_high": float(high)}


def _build_diagnostics(
    by_method: Mapping[str, Sequence[Mapping[str, Any]]],
    summaries: Mapping[str, Mapping[str, Mapping[str, float]]],
) -> dict[str, Any]:
    oracle_reward = _summary_value(summaries, "oracle_upper_bound", "cumulative_reward")
    rscb_reward = _summary_value(summaries, "full_rscb_mc", "cumulative_reward")
    thompson_fp = _summary_value(summaries, "thompson", "false_positive_rate")
    risk_fp = _summary_value(summaries, "risk_sensitive_thompson", "false_positive_rate")
    rscb_fp = _summary_value(summaries, "full_rscb_mc", "false_positive_rate")
    acceptance_ok = min(risk_fp, rscb_fp) <= thompson_fp + 1e-12
    warning = ""
    if not acceptance_ok:
        warning = (
            "WARNING: neither RSCB-MC nor risk_sensitive_thompson matched or improved vanilla "
            "thompson on false_positive_rate in this offline replay."
        )
    return {
        "oracle_gap_full_rscb_mc_cumulative_reward": oracle_reward - rscb_reward,
        "full_rscb_mc_minus_thompson": _paired_diff(by_method, "full_rscb_mc", "thompson", "cumulative_reward"),
        "full_rscb_mc_minus_linucb": _paired_diff(by_method, "full_rscb_mc", "linucb", "cumulative_reward"),
        "full_rscb_mc_minus_static_hybrid_with_abstention": _paired_diff(
            by_method,
            "full_rscb_mc",
            "static_hybrid_with_abstention",
            "cumulative_reward",
        ),
        "thompson_false_positive_rate": thompson_fp,
        "risk_sensitive_thompson_false_positive_rate": risk_fp,
        "full_rscb_mc_false_positive_rate": rscb_fp,
        "case_success_summary": _case_success_summary(by_method),
        "false_positive_acceptance_criterion_met": acceptance_ok,
        "warning": warning,
    }


def _case_success_summary(by_method: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, dict[str, float]]:
    summary: dict[str, dict[str, float]] = {}
    for method in METHODS:
        runs = by_method.get(method, [])
        total_success = 0.0
        total_failures = 0.0
        total_episodes = 0.0
        for result in runs:
            metrics = result.get("metrics", {})
            if not isinstance(metrics, Mapping):
                continue
            total_success += _safe_float(metrics.get("success_count"))
            total_failures += _safe_float(metrics.get("failure_count"))
            total_episodes += _safe_float(result.get("episode_count"))
        summary[method] = {
            "total_success_count": _round_metric(total_success),
            "total_failure_count": _round_metric(total_failures),
            "total_episode_count": _round_metric(total_episodes),
            "success_rate": _round_metric(total_success / total_episodes if total_episodes else 0.0),
        }
    return summary


def write_algorithm_comparison_outputs(comparison: Mapping[str, Any], output_dir: str | Path) -> None:
    directory = ensure_dir(output_dir)
    results = comparison.get("results", [])
    by_seed = comparison.get("by_seed_rows", [])
    ci_rows = comparison.get("ci_rows", [])
    write_csv(directory / "algorithm_comparison_results.csv", _as_mapping_sequence(results), fieldnames=RESULT_FIELDS)
    write_json(
        directory / "algorithm_comparison_results.json",
        {
            "methods": comparison.get("methods", []),
            "seeds": comparison.get("seeds", []),
            "episode_count": comparison.get("episode_count", 0),
            "results": results,
            "by_seed": by_seed,
            "ci": ci_rows,
            "diagnostics": comparison.get("diagnostics", {}),
            "offline_limitation": comparison.get("offline_limitation", OFFLINE_LIMITATION_NOTE),
        },
    )
    write_csv(directory / "algorithm_comparison_by_seed.csv", _as_mapping_sequence(by_seed), fieldnames=BY_SEED_FIELDS)
    write_csv(directory / "algorithm_comparison_ci.csv", _as_mapping_sequence(ci_rows), fieldnames=CI_FIELDS)
    _write_markdown_report(directory / "algorithm_comparison_results.md", comparison)
    _write_stage_report(directory / "stage_10_algorithm_comparison.md", comparison)


def _as_mapping_sequence(rows: object) -> list[Mapping[str, Any]]:
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return []
    return [row for row in rows if isinstance(row, Mapping)]


def _markdown_table(rows: Sequence[Mapping[str, object]], headers: Sequence[str]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(row.get(header, "")) for header in headers) + " |")
    return "\n".join(lines)


def _format_diff(diff: Mapping[str, float]) -> str:
    return format_mean_ci(_safe_float(diff.get("mean")), _safe_float(diff.get("ci_low")), _safe_float(diff.get("ci_high")), precision=3)


def _write_markdown_report(path: Path, comparison: Mapping[str, Any]) -> None:
    diagnostics = comparison.get("diagnostics", {})
    diagnostic_map = diagnostics if isinstance(diagnostics, Mapping) else {}
    results = _as_mapping_sequence(comparison.get("results", []))
    main_headers = (
        "method",
        "average_reward",
        "cumulative_reward",
        "success_count",
        "success_rate",
        "safe_abstention_count",
        "safe_abstention_rate",
        "regret_proxy_vs_oracle",
        "false_positive_rate",
        "abstention_rate",
        "mean_token_cost",
    )
    success_summary = diagnostic_map.get("case_success_summary", {})
    rscb_success = _mapping_value(
        success_summary if isinstance(success_summary, Mapping) else {},
        "full_rscb_mc",
    )
    warning = str(diagnostic_map.get("warning", ""))
    lines = [
        "# Algorithm Comparison Results",
        "",
        "## Main table",
        "",
        _markdown_table(results, main_headers),
        "",
        "## Mean ± 95% CI",
        "",
        "All metric cells above are formatted as mean [95% CI] across deterministic replay seeds.",
        "",
        "## Oracle gap",
        "",
        f"Full RSCB-MC cumulative-reward oracle gap: {_round_metric(_safe_float(diagnostic_map.get('oracle_gap_full_rscb_mc_cumulative_reward')))}.",
        "",
        "## RSCB-MC policy differences",
        "",
        f"- RSCB-MC vs Thompson cumulative-reward difference: {_format_diff(_mapping_value(diagnostic_map, 'full_rscb_mc_minus_thompson'))}",
        f"- RSCB-MC vs LinUCB cumulative-reward difference: {_format_diff(_mapping_value(diagnostic_map, 'full_rscb_mc_minus_linucb'))}",
        f"- RSCB-MC vs static_hybrid_with_abstention cumulative-reward difference: {_format_diff(_mapping_value(diagnostic_map, 'full_rscb_mc_minus_static_hybrid_with_abstention'))}",
        "",
        "## Case success counts",
        "",
        (
            f"- Full RSCB-MC succeeded on {_round_metric(_safe_float(rscb_success.get('total_success_count')))} "
            f"of {_round_metric(_safe_float(rscb_success.get('total_episode_count')))} replay cases across all reported seeds "
            f"(success rate {_round_metric(_safe_float(rscb_success.get('success_rate')))})."
            if rscb_success
            else "- Full RSCB-MC case-success summary unavailable."
        ),
        "A success is counted as accepted/verified memory reuse or safe abstention. "
        "Safe abstention includes explicit abstain cases and abstaining instead of injecting on replay-labeled false-positive cases. "
        "`correct_abstention_count` is narrower and counts only cases whose expected decision is `abstain`.",
        "",
        "## False-positive safety interpretation",
        "",
        (
            "Acceptance criterion met: RSCB-MC or risk_sensitive_thompson is better than or equal to "
            "vanilla thompson on false_positive_rate."
            if bool(diagnostic_map.get("false_positive_acceptance_criterion_met"))
            else warning
        ),
        f"- Thompson false_positive_rate: {_round_metric(_safe_float(diagnostic_map.get('thompson_false_positive_rate')))}",
        f"- risk_sensitive_thompson false_positive_rate: {_round_metric(_safe_float(diagnostic_map.get('risk_sensitive_thompson_false_positive_rate')))}",
        f"- full_rscb_mc false_positive_rate: {_round_metric(_safe_float(diagnostic_map.get('full_rscb_mc_false_positive_rate')))}",
        "",
        "## Offline replay limitation",
        "",
        str(comparison.get("offline_limitation", OFFLINE_LIMITATION_NOTE)),
        "The action-conditioned labels in this script are deterministic proxies from replay metadata, not observed live counterfactual outcomes.",
        "",
    ]
    if warning:
        lines.extend(["## Warning", "", warning, ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def _mapping_value(mapping: Mapping[str, Any], key: str) -> Mapping[str, float]:
    value = mapping.get(key, {})
    return value if isinstance(value, Mapping) else {}


def _write_stage_report(path: Path, comparison: Mapping[str, Any]) -> None:
    diagnostics = comparison.get("diagnostics", {})
    diagnostic_map = diagnostics if isinstance(diagnostics, Mapping) else {}
    warning = str(diagnostic_map.get("warning", ""))
    lines = [
        "# Stage 10 Algorithm Comparison",
        "",
        "Status: generated by `experiments/run_algorithm_comparison.py`.",
        f"Methods: {', '.join(str(method) for method in comparison.get('methods', []))}.",
        f"Seeds: {', '.join(str(seed) for seed in comparison.get('seeds', []))}.",
        f"Replay episodes per seed: {comparison.get('episode_count', 0)}.",
        "",
        "Outputs:",
        "- `algorithm_comparison_results.csv`",
        "- `algorithm_comparison_results.json`",
        "- `algorithm_comparison_results.md`",
        "- `algorithm_comparison_by_seed.csv`",
        "- `algorithm_comparison_ci.csv`",
        "",
        "Safety criterion:",
        (
            "- Passed: RSCB-MC or risk_sensitive_thompson is no worse than thompson on false_positive_rate."
            if bool(diagnostic_map.get("false_positive_acceptance_criterion_met"))
            else f"- {warning}"
        ),
        "",
        "Limitation:",
        f"- {comparison.get('offline_limitation', OFFLINE_LIMITATION_NOTE)}",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic paper algorithm-comparison replay.")
    parser.add_argument("--data-dir", default="data/paper_seed", help="Directory containing feedback_replay.jsonl.")
    parser.add_argument("--config-dir", default="configs/rl", help="Directory containing RL method JSON configs.")
    parser.add_argument("--output-dir", default="reports/paper", help="Directory for paper reports.")
    parser.add_argument("--seeds", default=",".join(str(seed) for seed in DEFAULT_SEEDS), help="Comma-separated deterministic seeds.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    comparison = evaluate_algorithm_comparison(
        args.data_dir,
        args.config_dir,
        seeds=parse_seeds(str(args.seeds)),
        methods=METHODS,
    )
    write_algorithm_comparison_outputs(comparison, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
