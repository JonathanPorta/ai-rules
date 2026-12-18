# Canonical command surface for the ai-rules repository (Rule 07).
# The same targets run locally and in CI. Compatible with GNU Make 3.81.

SHELL := /bin/bash
.DEFAULT_GOAL := help

GEN := generator/run.sh

.PHONY: help setup check test install-test docs clean

help: ## List the available targets
	@awk 'BEGIN { FS = ":.*## " } /^[a-zA-Z_-]+:.*## / { printf "  %-14s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

setup: ## Create the isolated generator environment (pinned, hash-checked; needs network once)
	@$(GEN) --setup

check: ## Fast static checks: shell syntax, lint, hidden Unicode, baseline, catalog, schema, docs coverage
	@scripts/check.sh

test: check ## Full ordinary suite: static checks plus every generator test
	@$(GEN) --python -m unittest discover -s tests/generator -t . -p 'test_*.py'

install-test: ## Real subtree install and upgrade against local repositories (no network)
	@scripts/test-install-upgrade.sh

docs: ## Build the settings reference into _site/ from the catalog, schema and generated fixtures
	@$(GEN) --python -m ai_rules_generator.dev docs --out _site

clean: ## Remove build output (_site/)
	@rm -rf _site
