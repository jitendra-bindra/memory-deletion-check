.PHONY: dev lint format typecheck test check lock demo

dev:
	uv sync --all-groups

lint:
	uv run ruff format --check .
	uv run ruff check .
	uv run ty check src adapters scripts examples

format:
	uv run ruff format .
	uv run ruff check --fix .

test:
	uv run pytest

# Everything a pull request must pass.
check: lint test

# Regenerate the hash-pinned lock file of one system: make lock SYSTEM=cognee
lock:
	@test -n "$(SYSTEM)" || (echo "usage: make lock SYSTEM=<system>" >&2; exit 2)
	uv run python scripts/update_lock.py $(SYSTEM)

# Run the pipeline against the fake system. Exits 1: it keeps deleted data on purpose.
demo:
	uv run memory-deletion-check run --system _fake
