# r2d2: common tasks. Run `make` to list them.

# smoke reads PROXY / IG_COOKIES / X_COOKIES from .env when there is one
ENV_FILE := $(if $(wildcard .env),--env-file .env,)

.DEFAULT_GOAL := help
.PHONY: help install run test smoke update-extractors docker-up docker-down docker-logs clean

help: ## List the available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  %-18s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Install dependencies (needs uv and ffmpeg)
	uv sync

.env:
	@echo "No .env yet: run 'cp .env.example .env', then set BOT_TOKEN and ALLOWED_CHAT_IDS." >&2; exit 1

run: .env ## Start the bot with the settings in .env
	uv run --env-file .env python -m r2d2

test: ## Run the test suite (offline)
	uv run pytest -q

smoke: ## Try one link end to end without Telegram: make smoke URL=https://x.com/...
	@test -n "$(URL)" || { echo "usage: make smoke URL=https://x.com/... (or an Instagram link)" >&2; exit 2; }
	uv run $(ENV_FILE) python scripts/smoke.py "$(URL)"

update-extractors: ## Upgrade gallery-dl and yt-dlp (after a site change), then run the tests
	uv lock --upgrade-package gallery-dl --upgrade-package yt-dlp
	uv sync
	uv run pytest -q

docker-up: .env ## Build and start the bot in Docker
	docker compose up -d --build

docker-down: ## Stop the bot in Docker
	docker compose down

docker-logs: ## Follow the bot's Docker logs
	docker compose logs -f

clean: ## Remove caches (keeps data/, cookies/ and .env)
	rm -rf .pytest_cache
	find src tests scripts -name __pycache__ -type d -prune -exec rm -rf {} +
