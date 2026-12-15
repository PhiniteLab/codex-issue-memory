# Roadmap

This page lists what the code already does and what is open. It makes no
performance claim: a feature listed as implemented is present in the code, and
whether it improves retrieval is a separate question that the items under
"Open work" are meant to answer.

## Implemented

Learning and ranking signals (see [ARCHITECTURE.md](ARCHITECTURE.md) for the modules):

- feedback updates variant and strategy statistics (`services/feedback_service.py`);
- per-error-family thresholds and ranking weights, loaded from a calibration profile that `calibrate-thresholds` and `calibrate-weights` write;
- decaying statistics (separate half-lives for strategy and variant data);
- implicit-rejection detection (`sweep-implicit`) and per-session memory with decay;
- preference rules and guardrails that persist across sessions;
- decision explanations in the `issue_match` response (`match`, `ambiguous`, `abstain`, with a reason);
- query normalization with synonym expansion and entity slots (`normalization/`);
- a strategy overlay (`learning/strategy_bandit.py`) that the registered configuration runs in shadow mode, which logs and does not reorder results;
- an experiment registry (`create-experiment`, `update-experiment`, `analyze-experiment`) and benchmark commands for retrieval, hard negatives, and merge stress.

Operations and safety:

- backups, verification, restore, and an automatic pre-migration backup ([UPGRADING.md](UPGRADING.md));
- a read-only `schema-version` check;
- an installer that registers nothing with Codex and does not touch the crontab unless asked (`--register-codex`, `--enable-backup`), with a matching uninstaller that keeps data by default ([INSTALLATION.md](INSTALLATION.md));
- secret redaction at write, private file modes, and a written threat model ([THREAT_MODEL.md](THREAT_MODEL.md));
- the RSCB-MC research module of the accompanying paper, offline, with an opt-in shadow mode that is off by default ([CONFIGURATION.md](CONFIGURATION.md#experimental-research-module-rscb-mc-shadow-mode)) and a reproduction pipeline for the paper's smoke-scale results ([paper/REPRODUCIBILITY.md](paper/REPRODUCIBILITY.md)).

## Open work

- **Evidence label on stored fixes.** The server does not check that a recorded fix was verified. Store and return a label that says what evidence a fix carries, instead of relying on the caller's word.
- **Live evaluation.** Measure retrieval policies in real Codex sessions (baseline decision policy, strategy overlay, RSCB-MC) before any statement that adaptive strategy selection helps. Until then the overlay and RSCB-MC stay in shadow mode.
- **Benchmark documentation.** State, for every compared policy in the benchmark reports, how it is configured and which implementation it shares with the others, so that a reader can see what a difference between two rows consists of.
- **Releases.** Tagged releases built by CI; the procedure is in [RELEASING.md](RELEASING.md).

## Not planned

- native Windows or macOS support (see [COMPATIBILITY.md](COMPATIBILITY.md));
- a hosted or multi-user service: the MCP server has no caller authentication and is meant to run locally for one user;
- merging this project with `rl-developer-memory`, a separate public project (see the root [README](../README.md#related-repositories)).
