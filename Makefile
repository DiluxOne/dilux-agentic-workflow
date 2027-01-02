include dx.mk

# `make pre-pr` runs what the pull request and the merge queue run, in their
# order: verify.yml, then mutations.yml, then the behavioural layer, then the
# organisation's checks (dx.mk). Every line runs under `bash -euo pipefail` and
# the targets never in parallel, so the first failure stops it there.
#
# Left to CI, and said here so nobody reads them as forgotten: the faults the
# change can alter the answer of (`mutate.py --select`), which a change to how
# they are judged makes the whole list, hours on one machine. mutations.yml runs
# them in as many shards as `mutate.py --plan-shards` computes, required before a
# merge (#78, #130, #233). Here, what takes seconds: the anchors, with a line for
# each fault the change adds, the plan and its cover, and the ledger of the checks
# no fault catches anything with.
SHELL := bash
.SHELLFLAGS := -euo pipefail -c
.NOTPARALLEL:

# What a pull request is diffed against: its base branch.
BASE ?= origin/main
MODEL ?= opencode/claude-sonnet-5

# The OpenSpec validator is an npm package (#212). DAW needs no npm, so where
# there is none this says so and goes on: verify.yml has it, and never skips it.
NPM ?= $(shell command -v npm)

# CI runs the suite in shards and adds their reports back up (#137); here it
# runs whole, in one report, and the same cover reads it.
SUITE_REPORT := $(or $(TMPDIR),/tmp)/daw-suite-report.txt

# A CI runner may lack what the suite needs, so there it is installed before the
# first check (#270), from the one list in scripts/suite_tools.sh. On a person's
# machine nothing is: `CI` is not set, and the suite says what is missing.
#
# A user who cannot write to the system's folders gets them in PYTHONUSERBASE,
# which every command below is told: a test gives a process another HOME, where
# Python would look for that folder in vain. Its bin/ goes last on the PATH, so
# nothing in it hides a tool of the machine.
SUITE_TOOLS :=
ifneq ($(strip $(CI)),)
PYTHONUSERBASE := $(or $(PYTHONUSERBASE),$(HOME)/.local)
PATH := $(PATH):$(PYTHONUSERBASE)/bin
export PYTHONUSERBASE PATH
SUITE_TOOLS := suite-tools
.PHONY: suite-tools
suite-tools:
	bash scripts/suite_tools.sh
endif

# One rule, never two: dx.mk gives `pre-pr` its recipe, and then make 3.81, the
# one macOS has, puts what a second rule adds before what the first one asked,
# so the tools would come after every check.
.PHONY: verify mutations behavioral
pre-pr: $(SUITE_TOOLS) verify mutations behavioral

verify:
	python3 scripts/lint_method.py
	python3 scripts/check_versions.py --since "$(BASE)"
	python3 scripts/check_commits.py --since "$(BASE)"
	python3 evals/runner.py --repo . --offline
	python3 evals/runner.py --repo . --offline --control
	python3 scripts/lint_kill_map.py --repo .
	$(if $(strip $(NPM)),python3 scripts/check_openspec.py,@echo "openspec: skipped, there is no npm here; verify.yml runs it")
	python3 scripts/suite_shards.py --plan
	bash scripts/verify_install.sh --report "$(SUITE_REPORT)"
	python3 scripts/suite_shards.py --cover "$(SUITE_REPORT)"
	python3 scripts/suite_shards.py --measure --run local "$(SUITE_REPORT)"

# The faults the change selects and the shards planned for them, which CI's
# coverage job is handed by its plan job: here the same ones, checked the same way.
SELECTED := $(or $(TMPDIR),/tmp)/daw-selected-faults.txt
PLANNED := $(or $(TMPDIR),/tmp)/daw-planned-shards.txt

mutations:
	python3 scripts/mutate.py --check-anchors --base "$(BASE)"
	python3 scripts/mutate.py --select --base "$(BASE)" > "$(SELECTED)"
	python3 scripts/mutate.py --plan-shards --faults "$$(paste -sd, "$(SELECTED)")" > "$(PLANNED)"
	python3 scripts/kill_map_ledger.py --ledger docs/CHECKS-THAT-CANNOT-FAIL.md
	python3 scripts/mutate.py --cover .github/workflows/mutations.yml --faults "$$(paste -sd, "$(SELECTED)")" --shards "$$(sed -n 's/^mutations-shards=//p' "$(PLANNED)")"

# The layer that needs a model (behavioral.yml, run on demand there). Without
# a key or the CLI it measures nothing, so it says so and is not counted.
behavioral:
	@if [ -z "$${OPENCODE_API_KEY:-}" ] || ! command -v opencode >/dev/null; then \
	  echo "behavioral: skipped, no model configured (OPENCODE_API_KEY and the opencode CLI); behavioral.yml runs it on demand"; \
	else \
	  python3 evals/runner.py --repo . --kinds behavioral --agent opencode --model "$(MODEL)"; \
	  python3 evals/runner.py --repo . --kinds behavioral --agent opencode --model "$(MODEL)" --control; \
	fi
