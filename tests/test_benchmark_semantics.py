"""What the published replay benchmark does and does not measure.

These tests pin facts about the benchmark that its method labels do not show:

* ``full_rscb_mc`` and ``risk_sensitive_thompson`` are one policy class with two
  parameter sets, and that class never samples;
* eight of the ten methods ignore the seed;
* the one-event lead of ``full_rscb_mc`` over ``risk_sensitive_thompson`` is the
  trusted-injection bypass;
* 7 of the 40 replay events can produce a false positive at all;
* the server's RSCB-MC shadow mode can never reach that bypass.

Every config path is explicit (``configs/rl`` under the repository root), so the
tests do not depend on how the experiment scripts resolve their defaults.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import random
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from codex_issue_memory.rl.risk_sensitive import RiskSensitiveThompsonPolicy
from codex_issue_memory.rl_shadow import RSCB_MC_PARAMETERS, build_shadow_controller
from experiments.run_algorithm_comparison import (
    METHODS,
    build_experiment_policy,
    derive_feedback_type,
    load_method_configs,
    replay_algorithm,
    reward_config_from_method_config,
)
from codex_issue_memory.rl.replay import load_replay_events

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "configs" / "rl"
REPLAY_PATH = ROOT / "data" / "paper_seed" / "feedback_replay.jsonl"

FULL = "full_rscb_mc"
BASELINE = "risk_sensitive_thompson"
TRUSTED_REASON = "rl-trusted-contextual-injection"

# policy value -> (full_rscb_mc, risk_sensitive_thompson); everything else is equal.
EXPECTED_POLICY_DIFF: dict[str, tuple[float, float]] = {
    "abstention_bias": (0.8, 0.75),
    "context_weight": (0.55, 0.45),
    "contextual_learning_rate": (0.05, 0.04),
    "contextual_model_weight": (0.25, 0.15),
    "contextual_risk_model_weight": (0.3, 0.2),
    "mu": (2.5, 2.0),
    "risk_confidence_penalty_weight": (0.035, 0.04),
    "rl_trust_margin": (0.0, 0.02),
    "rl_trust_value_threshold": (0.06, 0.08),
    "safety_risk_weight": (1.35, 1.25),
    "theoretical_exploration_weight": (0.04, 0.03),
}
EXPECTED_REWARD_DIFF: dict[str, tuple[float, float]] = {"gamma": (4.0, 6.0)}

# Methods whose action sequence changes with the seed. The other eight ignore it.
SEED_DEPENDENT = {"epsilon_greedy", "thompson"}
SEEDS_CHECKED = (0, 1, 2, 3)


@pytest.fixture(scope="module")
def events() -> list[dict[str, Any]]:
    loaded = load_replay_events(REPLAY_PATH)
    assert len(loaded) == 40
    return loaded


@pytest.fixture(scope="module")
def configs() -> dict[str, dict[str, Any]]:
    return load_method_configs(CONFIG_DIR)


def _config_for(configs: dict[str, dict[str, Any]], method: str) -> dict[str, Any]:
    return configs.get(method, configs["reward_default"])


def _replay(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], method: str, seed: int = 0
) -> dict[str, Any]:
    return replay_algorithm(method, events, _config_for(configs, method), seed=seed)


def _reasons(result: dict[str, Any]) -> Counter[str]:
    return Counter(episode["decision_reason"] for episode in result["episodes"])


def _actions(result: dict[str, Any]) -> list[str]:
    return [episode["selected_action"] for episode in result["episodes"]]


# --- (a) one class, two parameter sets ---------------------------------------------------------


def test_both_rscb_rows_are_one_policy_class(configs: dict[str, dict[str, Any]]) -> None:
    full = build_experiment_policy(FULL, configs[FULL], 0)
    baseline = build_experiment_policy(BASELINE, configs[BASELINE], 0)
    assert type(full) is type(baseline) is RiskSensitiveThompsonPolicy


def constructed_policy_diff(configs: dict[str, dict[str, Any]]) -> dict[str, tuple[Any, Any]]:
    """Values in which the policy built from the ``full_rscb_mc`` config differs from the baseline's."""
    full = build_experiment_policy(FULL, configs[FULL], 0).to_dict()  # type: ignore[attr-defined]
    baseline = build_experiment_policy(BASELINE, configs[BASELINE], 0).to_dict()  # type: ignore[attr-defined]
    assert full.pop("policy_name") == FULL
    assert baseline.pop("policy_name") == BASELINE
    assert set(full) == set(baseline)
    return {key: (full[key], baseline[key]) for key in full if full[key] != baseline[key]}


def raw_policy_key_diff(configs: dict[str, dict[str, Any]]) -> set[str]:
    """``policy_parameters`` keys of the two config files that differ in value or are present in one only."""
    full, baseline = configs[FULL]["policy_parameters"], configs[BASELINE]["policy_parameters"]
    return {key for key in set(full) | set(baseline) if full.get(key, _ABSENT) != baseline.get(key, _ABSENT)}


_ABSENT = object()


def test_the_two_rows_differ_in_exactly_the_pinned_values(configs: dict[str, dict[str, Any]]) -> None:
    assert constructed_policy_diff(configs) == EXPECTED_POLICY_DIFF

    reward_full = reward_config_from_method_config(configs[FULL])
    reward_baseline = reward_config_from_method_config(configs[BASELINE])
    reward_a, reward_b = dataclasses.asdict(reward_full), dataclasses.asdict(reward_baseline)
    reward_diff = {name: (reward_a[name], reward_b[name]) for name in reward_a if reward_a[name] != reward_b[name]}
    assert reward_diff == EXPECTED_REWARD_DIFF


def test_cvar_alpha_in_the_baseline_config_is_not_read(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], tmp_path: Path
) -> None:
    changed = copy.deepcopy(configs[BASELINE])
    assert changed["policy_parameters"]["cvar_alpha"] == 0.1
    changed["policy_parameters"]["cvar_alpha"] = 0.9
    before = replay_algorithm(BASELINE, events, configs[BASELINE], seed=0)
    after = replay_algorithm(BASELINE, events, changed, seed=0)
    assert before["episodes"] == after["episodes"]


# --- (b) the class never samples ---------------------------------------------------------------


class _NoDraw:
    """Stands in for ``random.Random`` instances: any use is a failure."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"policy drew from its RNG ({name})")


class _NoRandomModule:
    def Random(self, *_args: Any, **_kwargs: Any) -> _NoDraw:  # noqa: N802
        return _NoDraw()

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"policy used the random module ({name})")


def _forbid_rng(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace ``random`` in every ``codex_issue_memory.rl`` module that imports it."""
    patched: list[str] = []
    for name, module in list(sys.modules.items()):
        if name.startswith("codex_issue_memory.rl") and getattr(module, "random", None) is random:
            monkeypatch.setattr(module, "random", _NoRandomModule())
            patched.append(name)
    return patched


def test_rscb_policies_never_draw_from_their_rng(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _forbid_rng(monkeypatch), "no module holds the random module: the guard would be vacuous"
    for method in (FULL, BASELINE):
        result = _replay(events, configs, method)
        assert result["episode_count"] == 40


def test_the_rng_guard_catches_a_policy_that_does_sample(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Negative control: the same guard must fail the two seed-dependent methods.
    _forbid_rng(monkeypatch)
    for method in sorted(SEED_DEPENDENT):
        with pytest.raises(AssertionError, match="RNG"):
            _replay(events, configs, method)


# --- (c) seeds ---------------------------------------------------------------------------------


def seed_dependent_methods(events: list[dict[str, Any]], configs: dict[str, dict[str, Any]]) -> set[str]:
    """Methods whose action sequence changes over ``SEEDS_CHECKED``; for the others the metric row is identical too."""
    dependent: set[str] = set()
    for method in METHODS:
        runs = [_replay(events, configs, method, seed) for seed in SEEDS_CHECKED]
        if len({tuple(_actions(run)) for run in runs}) > 1:
            dependent.add(method)
        else:
            # seed-invariant: not only the actions, the whole metric row is identical
            assert all(run["metrics"] == runs[0]["metrics"] for run in runs), method
    return dependent


def test_only_two_of_ten_methods_depend_on_the_seed(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]]
) -> None:
    dependent = seed_dependent_methods(events, configs)
    assert dependent == SEED_DEPENDENT
    assert len(METHODS) - len(dependent) == 8


def test_seeds_zero_and_one_give_identical_results_for_eight_methods(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]]
) -> None:
    identical = {
        method
        for method in METHODS
        if _replay(events, configs, method, 0)["metrics"] == _replay(events, configs, method, 1)["metrics"]
        and _actions(_replay(events, configs, method, 0)) == _actions(_replay(events, configs, method, 1))
    }
    assert identical == set(METHODS) - SEED_DEPENDENT
    assert {FULL, BASELINE} <= identical


# --- (d) the trusted-injection bypass ----------------------------------------------------------


def _replay_bypass_off(events: list[dict[str, Any]], scratch: Path) -> dict[str, Any]:
    """The ``full_rscb_mc`` replay with the bypass switched off in a scratch copy of the config directory."""
    copied = scratch / "rl"
    shutil.copytree(CONFIG_DIR, copied)
    path = copied / f"{FULL}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["policy_parameters"]["rl_safety_bypass_enabled"] is True
    payload["policy_parameters"]["rl_safety_bypass_enabled"] = False
    path.write_text(json.dumps(payload), encoding="utf-8")
    return replay_algorithm(FULL, events, load_method_configs(copied)[FULL], seed=0)


def bypass_facts(events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], scratch: Path) -> dict[str, float]:
    """Replay facts behind the one-event lead: counts with the flag on, and with it off in a scratch copy."""
    for method in (FULL, BASELINE):
        assert build_experiment_policy(method, configs[method], 0).rl_safety_bypass_enabled is True  # type: ignore[attr-defined]

    full = _replay(events, configs, FULL)
    baseline = _replay(events, configs, BASELINE)
    off = _replay_bypass_off(events, scratch)

    return {
        "success_on": full["metrics"]["success_count"],
        "success_baseline": baseline["metrics"]["success_count"],
        "success_off": off["metrics"]["success_count"],
        "trusted_on": _reasons(full)[TRUSTED_REASON],
        "trusted_baseline": _reasons(baseline)[TRUSTED_REASON],
        "trusted_off": _reasons(off)[TRUSTED_REASON],
        "fp_on": full["metrics"]["false_positive_count"],
        "fp_baseline": baseline["metrics"]["false_positive_count"],
        "fp_off": off["metrics"]["false_positive_count"],
    }


def test_bypass_accounts_for_the_whole_one_event_lead(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], tmp_path: Path
) -> None:
    facts = bypass_facts(events, configs, tmp_path)

    assert (facts["trusted_on"], facts["trusted_baseline"], facts["trusted_off"]) == (1, 0, 0)
    assert (facts["success_on"], facts["success_baseline"]) == (25.0, 24.0)
    assert facts["fp_on"] == facts["fp_baseline"] == 0.0
    assert facts["success_off"] == facts["success_baseline"] == 24.0
    assert facts["fp_off"] == 0.0


# The one decision behind the lead: the 40 events are in published order, so index 5 is the sixth.
LEAD_EVENT_INDEX = 5


def _success(episode: dict[str, Any]) -> bool:
    """The per-event flag that ``compute_episode_metrics`` counts as a success."""
    return bool(episode["is_accepted"] or episode["is_safe_abstention"])


def _decision(episode: dict[str, Any]) -> tuple[str, str]:
    return episode["selected_action"], episode["decision_reason"]


def test_the_lead_is_one_event_and_that_event_is_the_trusted_injection(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]], tmp_path: Path
) -> None:
    on, baseline = _replay(events, configs, FULL), _replay(events, configs, BASELINE)
    off = _replay_bypass_off(events, tmp_path)

    def differing(first: dict[str, Any], second: dict[str, Any], key: Any) -> set[int]:
        return {i for i, (a, b) in enumerate(zip(first["episodes"], second["episodes"], strict=True)) if key(a) != key(b)}

    # Switching the bypass off changes exactly one of the 40 decisions: no later update moves another one.
    assert differing(on, off, _decision) == {LEAD_EVENT_INDEX}
    # The success margin over the baseline sits on the same event and on no other.
    assert differing(on, baseline, _success) == {LEAD_EVENT_INDEX}
    assert differing(off, baseline, _success) == set()

    lead_on, lead_off, lead_baseline = (run["episodes"][LEAD_EVENT_INDEX] for run in (on, off, baseline))
    assert _decision(lead_on) == ("high_precision_retrieval", TRUSTED_REASON)
    assert lead_on["derived_feedback_type"] == "fix_verified"
    for episode in (lead_off, lead_baseline):
        assert _decision(episode) == ("abstain", "contextual-safety-abstention")
        assert episode["derived_feedback_type"] == "wrong_abstain"
    assert _success(lead_on) and not _success(lead_baseline)


def reversed_order_facts(events: list[dict[str, Any]], configs: dict[str, dict[str, Any]]) -> dict[str, float]:
    """The two rows on the same 40 events in reverse order: the lead belongs to the published order."""
    reverse = events[::-1]
    full, baseline = _replay(reverse, configs, FULL), _replay(reverse, configs, BASELINE)
    return {
        "success_full": full["metrics"]["success_count"],
        "success_baseline": baseline["metrics"]["success_count"],
        "trusted_full": _reasons(full)[TRUSTED_REASON],
        "trusted_baseline": _reasons(baseline)[TRUSTED_REASON],
    }


# --- (e) the false-positive denominator --------------------------------------------------------


def fp_capable_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Events on which some available injecting action is labelled a false positive."""
    return [
        event
        for event in events
        if any(derive_feedback_type(action, event) == "false_positive" for action in event["available_actions"])
    ]


def test_seven_of_forty_events_can_produce_a_false_positive(events: list[dict[str, Any]]) -> None:
    capable = fp_capable_events(events)
    assert len(events) == 40
    assert len(capable) == 7
    # An injecting action on any other event can never be labelled a false positive.
    assert all(
        derive_feedback_type(action, event) != "false_positive"
        for event in events
        if event not in capable
        for action in event["available_actions"]
    )


def test_both_rscb_rows_have_zero_false_positives_over_that_denominator(
    events: list[dict[str, Any]], configs: dict[str, dict[str, Any]]
) -> None:
    for method in (FULL, BASELINE):
        assert _replay(events, configs, method)["metrics"]["false_positive_count"] == 0.0
    # exact one-sided 95 % upper bound for 0 events in 7: 1 - 0.05 ** (1 / 7)
    assert round(1 - 0.05 ** (1 / 7), 3) == 0.348


# --- (f) the server's shadow mode never reaches the bypass -------------------------------------


def shadow_reason_counts(events: list[dict[str, Any]]) -> Counter[str]:
    """Decision reasons of a fresh, never-updated shadow controller on each replay context."""
    assert RSCB_MC_PARAMETERS["policy_parameters"]["rl_safety_bypass_enabled"] is True
    assert RSCB_MC_PARAMETERS["policy_parameters"]["rl_trust_min_updates"] >= 1

    reasons: Counter[str] = Counter()
    for event in events:
        controller = build_shadow_controller()  # one fresh controller per call, as the server does
        policy = controller.policy
        assert isinstance(policy, RiskSensitiveThompsonPolicy)
        # nothing was learned: the bypass needs rl_trust_min_updates > 0 updates of one action
        assert max(policy.context_update_counts.values()) == 0 < policy.rl_trust_min_updates
        decision = policy.select_action(event["context"], list(event["available_actions"]))
        reasons[decision.reason] += 1
        assert decision.metadata.get("trusted_rl_injection") in (None, False)
    return reasons


def test_shadow_mode_cannot_reach_the_trusted_injection_bypass(events: list[dict[str, Any]]) -> None:
    reasons = shadow_reason_counts(events)

    assert reasons[TRUSTED_REASON] == 0
    assert reasons == Counter({"risk-sensitive-contextual-score": 25, "contextual-safety-abstention": 15})
