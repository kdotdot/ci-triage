.DEFAULT_GOAL := help

CONFIG ?= rules
PYTHON := uv run --no-sync python

.PHONY: help setup deps data models serve test eval \
        eval-dev check verify deps-client build-client \
		test-client check-client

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