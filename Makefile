.PHONY: check test cov lint-imports sim bench

check: test cov lint-imports
	uv run ruff check .
	uv run mypy src/

test:
	uv run pytest

cov:
	uv run pytest --cov=aegis --cov-report=term-missing --cov-report=html

lint-imports:
	uv run lint-imports

sim:
	uv run python main.py --profile sim_lite --command "امسح الساحل الشرقي"

bench:
	uv run python scripts/bench_bus.py
