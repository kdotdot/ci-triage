.DEFAULT_GOAL := help

CONFIG ?= rules
PYTHON := uv run --no-sync python
PYTEST := $(PYTHON) -m pytest

.PHONY: help setup deps data models serve test eval \
        eval-dev check verify deps-client build-client \
		test-client check-client test-unit test-integration \
		test-coverage format format-check lint lint-fix

help:
	@echo "make setup    Install dependencies and assets"
	@echo "make serve    Start HTTP service"
	@echo "make test     Run tests"
	@echo "make eval     Run final evaluation"
	@echo "make eval-dev Run development evaluation"

setup: deps
	$(MAKE) data
	$(MAKE) models
	$(MAKE) verify

deps:
	uv sync --locked
	npm --prefix client ci

data:
	$(PYTHON) scripts/download_dataset.py

models:
	$(PYTHON) scripts/download_models.py

verify:
	$(PYTHON) scripts/verify_assets.py

serve:
	uv run --no-sync ci-triage-server --config $(CONFIG)

test:
	uv run --no-sync pytest
	$(MAKE) test-client
	$(MAKE) test-unit

eval: verify
	$(PYTHON) -m evaluation.runner --split eval

eval-dev:
	$(PYTHON) -m evaluation.runner --split validation

check:
	uv run --no-sync ruff check .
	$(MAKE) check-client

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

check: format-check lint
