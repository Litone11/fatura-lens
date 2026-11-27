.PHONY: install fmt lint typecheck test test-all up down logs eval-data eval

install:
	uv sync

fmt:
	uv run ruff format .
	uv run ruff check --fix .

lint:
	uv run ruff format --check .
	uv run ruff check .

typecheck:
	uv run mypy .

test:
	uv run pytest -m "not db and not parsing and not llm"

test-all:
	uv run pytest -m "not llm"

up:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f api worker

eval-data:
	uv run python -m eval.generator --n 500 --seed 42 --out data/synthetic

eval:
	uv run python -m eval.run_eval --data data/synthetic --provider fake --fake-error-rate 0.05

eval-real:
	uv run python -m eval.run_eval --data data/synthetic --provider anthropic --limit 20 --max-cost 2
