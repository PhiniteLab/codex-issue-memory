"""RSCB-MC reinforcement-learning core for issue-memory control."""

from __future__ import annotations

from .actions import available_default_actions, get_action_metadata, validate_action
from .context import RLContextBuilder
from .controller import RiskSensitiveMemoryController
from .rewards import (
    FEEDBACK_TYPES,
    compute_reward,
    default_reward_config,
    false_positive_sensitive_reward_config,
    load_reward_config,
)

from .baselines import EpsilonGreedyPolicy, StaticAbstentionPolicy, StaticPolicy, UCB1Policy
from .linucb_policy import LinUCBPolicy
from .oracle import OracleUpperBoundPolicy
from .risk_sensitive import RiskSensitiveThompsonPolicy
from .thompson_policy import ThompsonPolicy


from .comparison import (
    SUPPORTED_POLICY_NAMES,
    build_policy_by_name,
    compare_policies,
    list_supported_policies,
)
from .off_policy_eval import (
    METRIC_NAMES,
    OFFLINE_LIMITATION_NOTE,
    compute_off_policy_metrics,
    evaluate_off_policy,
    evaluate_policy_results,
)
from .replay import load_replay_events, replay_multiple_policies, replay_policy, write_replay_results

from .types import (
    EpisodeResult,
    MemoryActionOutput,
    PolicyDecision,
    PolicyMetrics,
    RLContext,
    ReplayEvent,
    RewardComponents,
    RewardConfig,
)

__all__ = [
    "RLContext",
    "RewardConfig",
    "RewardComponents",
    "PolicyDecision",
    "ReplayEvent",
    "PolicyMetrics",
    "MemoryActionOutput",
    "EpisodeResult",
    "RLContextBuilder",
    "RiskSensitiveMemoryController",
    "FEEDBACK_TYPES",
    "compute_reward",
    "load_reward_config",
    "default_reward_config",
    "false_positive_sensitive_reward_config",
    "get_action_metadata",
    "validate_action",
    "available_default_actions",
    "StaticPolicy",
    "StaticAbstentionPolicy",
    "EpsilonGreedyPolicy",
    "UCB1Policy",
    "ThompsonPolicy",
    "RiskSensitiveThompsonPolicy",
    "LinUCBPolicy",
    "OracleUpperBoundPolicy",
    "write_replay_results",
    "replay_multiple_policies",
    "replay_policy",
    "load_replay_events",
    "OFFLINE_LIMITATION_NOTE",
    "evaluate_off_policy",
    "compute_off_policy_metrics",
    "evaluate_policy_results",
    "METRIC_NAMES",
    "SUPPORTED_POLICY_NAMES",
    "list_supported_policies",
    "compare_policies",
    "build_policy_by_name",
]
