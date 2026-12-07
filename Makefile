.PHONY: check-contract-types help clean test test-unit test-integration test-cov test-impacte lint check check-frontend format install-dev version update-ytdlp perf-rebaseline openapi fixture harness

THRESHOLD := $(shell python3 scripts/get_coverage_threshold.py)
# Half the processors: the machine also serves production, so a test run
# never takes all of it.
WORKERS := $(shell echo $$(( ($$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4) + 1) / 2 )))

help:
	@echo "PersonalScraper — Available commands:"
	@echo "  make clean           - Remove build artifacts and cache files"
	@echo "  make test            - Run all tests with pytest"
	@echo "  make test-unit       - Run unit tests only (no coverage)"
	@echo "  make test-integration - Run integration tests only"
	@echo "  make test-cov        - Run tests with branch coverage at fail_under threshold"
	@echo "  make test-impacte    - Run only tests impacted by code changes (pytest-testmon)"
	@echo "  make lint            - Run ruff check + ruff format --check + mypy"
	@echo "  make check           - The lot-close gate: lint, guards, frontend (pytest and the maquette rules run in CI)"
	@echo "  make harness         - Run every maquette rule by hand (CI runs them on a lot PR)"
	@echo "  make format          - Format code with ruff"
	@echo "  make install-dev     - Install package in development mode with dev deps"
	@echo "  make version         - Show current version"
	@echo "  make update-ytdlp    - Upgrade yt-dlp + run network integration smoke test"
	@echo "  make perf-rebaseline - Run slow perf tests and write new baseline.json"
	@echo "  make openapi         - Export OpenAPI schema + regenerate frontend TS types"
	@echo "  make fixture         - Refresh the maquette follow fixture from acquire.db"

clean:
	@echo "Cleaning build artifacts..."
	rm -rf dist/ build/ *.egg-info personalscraper.egg-info
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete
	rm -rf .pytest_cache/ htmlcov/ .coverage
	@echo "Clean complete!"

test:
	@echo "Running tests..."
	python -m pytest -v -n $(WORKERS)

test-unit:
	@echo "Running unit tests..."
	python3 -m pytest tests/ --ignore=tests/integration --ignore=tests/e2e -q -n $(WORKERS)

test-integration:
	@echo "Running integration tests..."
	python3 -m pytest tests/integration/ -q -n $(WORKERS)

# Local iteration loop ONLY — selects tests whose recorded dependencies
# (.testmondata, built on first run) intersect the code changed since then.
# Runs single-process: testmon and xdist are incompatible. The FULL suite
# remains the gate everywhere it is one today (make test / make check).
# --testmon-forceselect: pyproject addopts pass -m (marker exclusions), and
# testmon silently deactivates selection under -m without this flag — the
# marker filter still applies to what testmon selects.
test-impacte:
	@echo "Running impacted tests only (pytest-testmon; full suite remains the gate)..."
	python3 -m pytest tests/ --ignore=tests/e2e -q --testmon --testmon-forceselect

test-cov:
	@echo "Running tests with branch coverage (fail_under=$(THRESHOLD))..."
	# Erase any leftover .coverage* files first — `parallel = true` writes
	# `.coverage.<host>.<pid>.<rand>` shards that can poison a subsequent
	# run on a dirty tree. Reproducible from any state.
	python3 -m coverage erase
	python3 -m pytest tests/ --ignore=tests/e2e -q --no-header -n $(WORKERS) \
		--cov=personalscraper --cov-branch --cov-report=xml --cov-report=term \
		--cov-fail-under=$(THRESHOLD)

lint:
	@echo "Running linter..."
	uv run --locked --extra dev ruff check personalscraper/ tests/ scripts/ webui/ frontend/scripts/
	uv run --locked --extra dev ruff format --check personalscraper/ tests/
	uv run --locked --extra dev mypy personalscraper/

check: lint
	python3 scripts/check-typed-api.py
	python3 scripts/check-pragma-discipline.py
	python3 scripts/check-css-tokens.py
	python3 scripts/check-compositor-css.py
	python3 scripts/check-tailwind-confinement.py
	python3 scripts/check-component-once.py
	python3 scripts/check-i18n-placeholders.py
	python3 scripts/check-command-safety.py
	python3 scripts/check-viewport-directives.py
	python3 scripts/check-poster-box.py
	python3 scripts/compare-contracts.py --check --have v1
	@echo "Checking OpenAPI drift..."
	@if [ -d frontend/node_modules ]; then $(MAKE) openapi && git diff --exit-code frontend/openapi.json frontend/src/api/schema.d.ts contract/openapi.generated.json; else echo "openapi-drift: skipped (frontend/node_modules absent)"; fi
	@if [ -d webui/design/node_modules ]; then (test -d webui/design/tools/contract-types/node_modules || (cd webui/design/tools/contract-types && npm ci)) && $(MAKE) check-contract-types; else echo "contract-types: skipped (webui/design/node_modules absent)"; fi
	@if [ -d frontend/node_modules ]; then $(MAKE) check-frontend; else echo "check-frontend: skipped (frontend/node_modules absent)"; fi

format:
	@echo "Formatting code..."
	python -m ruff format personalscraper/ tests/
	python -m ruff check --fix personalscraper/ tests/

install-dev:
	@echo "Installing PersonalScraper in development mode..."
	uv sync --locked --extra dev

version:
	@echo "Current version:"
	@python -c "from personalscraper import __version__; print(__version__)"

update-ytdlp:
	@echo "Updating yt-dlp..."
	uv lock --upgrade-package yt-dlp
	uv sync --locked --extra dev
	@echo "Running yt-dlp integration test (requires TRAILER_INTEGRATION_TESTS=1)..."
	TRAILER_INTEGRATION_TESTS=1 python -m pytest tests/scraper/test_ytdlp_downloader.py -v -m network

perf-rebaseline:
	@echo "Running perf regression tests and updating baseline.json..."
	PERF_REBASELINE=1 python -m pytest -m slow tests/e2e/perf/test_indexer_perf.py -v
	@echo "baseline.json updated with fresh measurements."

fixture:
	@echo "Refreshing the maquette fixture from acquire.db..."
	python3 scripts/refresh-maquette-fixture.py --apply
	@echo "Then: webui/harness/run.sh (the script rebuilds and re-copies itself)"

openapi:
	@echo "Exporting OpenAPI schema..."
	uv run --locked --extra dev python scripts/export-openapi.py
	uv run --locked --extra dev python scripts/export-openapi.py --v1
	@echo "Regenerating frontend TypeScript types..."
	cd frontend && npm run gen-api
	@echo "OpenAPI schema and TS types are up to date."

check-contract-types:
	@echo "Regenerating the maquette contract types and refusing any difference..."
	@# THE EXEMPTION THIS TARGET EARNS. `contract/types.d.ts` is stepped
	@# over by the module-size ceiling and by the vocabulary arm, on the grounds
	@# that nobody writes it. That claim is only worth what this check is: the
	@# file is regenerated from the contract and any difference is refused, so a
	@# file carrying a line a human typed fails here. Both guards name this
	@# target as the proof behind their exemption.
	cd webui/design && npm run generate-contract-types
	git diff --exit-code webui/design/src/contract/types.d.ts

check-frontend:
	@echo "Running frontend typecheck..."
	cd frontend && npm run typecheck
	@echo "Running maquette shell typecheck..."
	@if [ -d webui/design/node_modules ]; then cd webui/design && npm run typecheck; else echo "maquette-typecheck: skipped (webui/design/node_modules absent)"; fi
	@echo "Running the operation-rights stamp under node..."
	@if [ -d webui/design/node_modules ]; then cd webui/design && npm run stamp-operation-rights && cd ../.. && git diff --exit-code contract/openapi.json; else echo "stamp-operation-rights: skipped (webui/design/node_modules absent)"; fi
	@echo "Running frontend lint..."
	cd frontend && npm run lint
	cd frontend && npm run lint:ds
	@echo "Running frontend tests..."
	cd frontend && npm run test -- --run
	@if [ -d webui/design/node_modules ]; then cd webui/design && npm test; else echo "maquette-tests: skipped (webui/design/node_modules absent)"; fi
	@echo "Running frontend build..."
	cd frontend && npm run build

harness:
	@echo "Running every maquette rule (CI runs it on a lot's pull request)..."
	webui/harness/run.sh
