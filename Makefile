# Paper experiment pipeline targets for codex-issue-memory.
# Override variables as needed, e.g. `make paper-all-full PYTHON=venv/bin/python`.

PYTHON ?= $(shell if [ -x venv/bin/python ]; then echo venv/bin/python; elif command -v python3 >/dev/null 2>&1; then command -v python3; else command -v python; fi)
PAPER_PYTHONPATH ?= src
PAPER_CLI ?= PYTHONPATH=$(PAPER_PYTHONPATH) $(PYTHON) -m codex_issue_memory.paper_cli
OUTPUT_DIR ?= reports/paper
DATA_DIR ?= data/paper_seed
DATA_SCALE ?= smoke
SEED ?= 0
SEEDS ?= 0,1
FULL_DATA_DIR ?= data/paper_benchmark
FULL_SEEDS ?= 0,1,2,3,4,5,6,7,8,9
AGENT_MAX_STEPS ?= 8
# Minimum total test coverage (percent of src/codex_issue_memory); CI runs `make coverage`.
COVERAGE_FLOOR ?= 80

.PHONY: \
	paper-build-smoke \
	paper-build-full \
	paper-validate-data \
	paper-retrieval \
	paper-paraphrase \
	paper-hard-negative \
	paper-abstention \
	paper-algorithm-comparison \
	paper-bandit \
	paper-reward-sensitivity \
	paper-ablation \
	paper-context-budget \
	paper-agent-dry-run \
	paper-report \
	paper-plots \
	paper-all-smoke \
	paper-all-full \
	paper-verify-smoke \
	paper-hot-path \
	coverage \
	ci

paper-build-smoke:
	$(PAPER_CLI) build-smoke --seed $(SEED) --output-dir data/paper_seed

paper-build-full:
	$(PAPER_CLI) build-full --seed $(SEED) --output-dir $(FULL_DATA_DIR)

paper-validate-data:
	$(PAPER_CLI) validate-data --data-dir $(DATA_DIR) --data-scale $(DATA_SCALE)

paper-retrieval:
	$(PAPER_CLI) retrieval --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seed $(SEED)

paper-paraphrase:
	$(PAPER_CLI) paraphrase --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seed $(SEED)

paper-hard-negative:
	$(PAPER_CLI) hard-negative --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seed $(SEED)

paper-abstention:
	$(PAPER_CLI) abstention --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seed $(SEED)

paper-algorithm-comparison:
	$(PAPER_CLI) algorithm-comparison --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seeds $(SEEDS)

paper-bandit:
	$(PAPER_CLI) bandit --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seeds $(SEEDS)

paper-reward-sensitivity:
	$(PAPER_CLI) reward-sensitivity --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seeds $(SEEDS)

paper-ablation:
	$(PAPER_CLI) ablation --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seeds $(SEEDS)

paper-context-budget:
	$(PAPER_CLI) context-budget --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seed $(SEED)

paper-agent-dry-run:
	$(PAPER_CLI) agent-dry-run --data-dir $(DATA_DIR) --output-dir $(OUTPUT_DIR) --seed $(SEED) --max-steps $(AGENT_MAX_STEPS)

paper-report:
	$(PAPER_CLI) report --output-dir $(OUTPUT_DIR)

paper-plots:
	$(PAPER_CLI) plots --output-dir $(OUTPUT_DIR)

paper-all-smoke:
	$(MAKE) paper-build-smoke DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-validate-data DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-retrieval DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-paraphrase DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-hard-negative DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-abstention DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-algorithm-comparison DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-bandit DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-reward-sensitivity DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-ablation DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-context-budget DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-agent-dry-run DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-report DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-plots DATA_DIR=data/paper_seed DATA_SCALE=smoke OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(SEEDS) PYTHON=$(PYTHON)

paper-all-full:
	$(MAKE) paper-build-full DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-validate-data DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-retrieval DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-paraphrase DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-hard-negative DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-abstention DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-algorithm-comparison DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-bandit DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-reward-sensitivity DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-ablation DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-context-budget DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-agent-dry-run DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-report DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)
	$(MAKE) paper-plots DATA_DIR=$(FULL_DATA_DIR) DATA_SCALE=full OUTPUT_DIR=$(OUTPUT_DIR) SEED=$(SEED) SEEDS=$(FULL_SEEDS) PYTHON=$(PYTHON)

# Regenerate the smoke results into a temporary directory and compare each file
# with the golden sha256 manifest (tests/fixtures/paper_smoke_sha256.json).
paper-verify-smoke:
	$(PYTHON) -m pytest -q -p no:cacheprovider tests/test_paper_smoke_reproduction.py

# Re-measure the per-decision latency of every method over the live-200 reconstruction
# (5 passes over the 40 smoke events). Not part of paper-all-smoke; writes to
# reports/hot_path/, never to reports/paper/. Optional: MACHINE_LABEL="my laptop".
paper-hot-path:
	PYTHONPATH=$(PAPER_PYTHONPATH) $(PYTHON) experiments/run_hot_path_timing.py --output-dir reports/hot_path $(if $(MACHINE_LABEL),--machine-label "$(MACHINE_LABEL)")

coverage:
	$(PYTHON) -m pytest -q --cov=codex_issue_memory --cov-report=term --cov-fail-under=$(COVERAGE_FLOOR)

# The checks CI runs, in the order it runs them (shellcheck, build and audit: see ci.yml).
ci:
	$(PYTHON) -m ruff check src tests scripts experiments agent_eval
	$(PYTHON) -m pyright
	$(PYTHON) scripts/validate_plugin_distribution.py
	$(MAKE) coverage PYTHON=$(PYTHON)
