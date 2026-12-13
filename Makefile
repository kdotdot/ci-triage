.DEFAULT_GOAL := help

CONFIG ?= positive-rules
PYTHON := uv run --no-sync python
PYTEST := $(PYTHON) -m pytest
EVAL_CONFIG ?= evaluation/configs/production.toml
EVAL_SPLIT ?= eval
EVAL_OUTPUT ?= evaluation/results/production_$(EVAL_SPLIT)
EVAL_HISTORY ?= --assume-first-triage
EVAL_ARGS ?=
TABLE_RUNS ?= $(EVAL_OUTPUT)

.PHONY: help setup deps data models serve test eval eval-with-frontier-reference eval-table eval-frontier \
        eval-dev check verify deps-client build-client \
		test-client check-client test-unit test-integration \
		test-coverage format format-check lint lint-fix \
		check-gpu

help:
	@echo "make setup    Install dependencies and assets"
	@echo "make eval     Evaluate local pipelines on EVAL and print a Markdown table"
	@echo "make test     Run tests"
	@echo "make serve    Start HTTP service"
	@echo "make check    Check formatting, lint and TypeScript types"

data:
	$(PYTHON) scripts/download_dataset.py

models:
	$(PYTHON) scripts/download_models.py

verify:
	$(PYTHON) scripts/verify_assets.py

setup: deps
	$(MAKE) data
	$(MAKE) models
	$(MAKE) verify

deps:
	uv sync --locked --group eval
	npm --prefix client ci

serve:
	uv run --no-sync ci-triage-server --config $(CONFIG)

test:
	$(PYTEST)
	$(MAKE) test-client

eval: EVAL_REFERENCE_ARGS = --no-frontier
eval-with-frontier-reference: EVAL_REFERENCE_ARGS =

eval eval-with-frontier-reference:
	$(PYTHON) -m evaluation.runner $(EVAL_REFERENCE_ARGS) --config "$(EVAL_CONFIG)" \
		--split "$(EVAL_SPLIT)" --output "$(EVAL_OUTPUT)" $(EVAL_HISTORY) $(EVAL_ARGS)
	@$(MAKE) --no-print-directory eval-table TABLE_RUNS="$(EVAL_OUTPUT)"

eval-table:
	@$(PYTHON) -m evaluation.table $(TABLE_RUNS)

eval-frontier:
	$(PYTHON) -m evaluation.frontier --config "$(EVAL_CONFIG)" \
		--split "$(EVAL_SPLIT)" $(EVAL_HISTORY) $(EVAL_ARGS)

eval-dev:
	$(MAKE) eval EVAL_SPLIT=train

check: format-check lint check-client

deps-client:
	npm --prefix client ci

build-client:
	npm --prefix client run build

test-client:
	npm --prefix client test

check-client:
	npm --prefix client run typecheck

test-unit:
	$(PYTEST) tests/unit/ -v

test-integration:
	$(PYTEST) tests/integration/ -v

test-coverage:
	$(PYTEST) tests/unit/ \
		--cov=ci_triage \
		--cov-report=term-missing \
		--cov-report=html

format:
	uv run --no-sync ruff format .

format-check:
	uv run --no-sync ruff format --check .

lint:
	uv run --no-sync ruff check .

lint-fix:
	uv run --no-sync ruff check --fix .

check-gpu:
	$(PYTHON) -c "from llama_cpp import llama_supports_gpu_offload; print(llama_supports_gpu_offload())"
