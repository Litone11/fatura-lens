.PHONY: install fmt lint typecheck test test-all up down logs eval-data eval eval-real \
	parse-cache finetune-data finetune fetch-adapter serve-local worker-local eval-local eval-data-ood \
	user web demo-data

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

# website account (asks for the password): make user EMAIL=ana@empresa.pt NAME="Ana Silva"
user:
	docker compose exec api python -m web.users add "$(EMAIL)" "$(NAME)"

# fresh invoices for a live demo, named after the expected result: data/demo/
demo-data:
	uv run python -m eval.demo_set

# API + website without Docker (needs Postgres and Redis): http://localhost:8000
web:
	uv run alembic upgrade head
	uv run uvicorn api.main:app --reload --port 8000

eval-data:
	uv run python -m eval.generator --n 500 --seed 42 --out data/synthetic

eval:
	uv run python -m eval.run_eval --data data/synthetic --provider fake --fake-error-rate 0.05

eval-real:
	uv run python -m eval.run_eval --data data/synthetic --provider anthropic --limit 20 --max-cost 2

# ---------------------------------------------------------------- local models
LOCAL_ADAPTER ?= models/faturalens-qwen3-1.7b-lora
LOCAL_BASE ?= mlx-community/Qwen3-1.7B-4bit

parse-cache:
	uv run --group parsing python -m eval.parse_cache --data data/synthetic --workers 4

finetune-data:
	uv run python -m eval.generator --n 2000 --seed 1001 --out data/train --layouts train --scan-rate 0.35 --prefix train
	uv run python -m eval.generator --n 150 --seed 1002 --out data/valid --layouts train --scan-rate 0.35 --prefix valid
	uv run --group parsing python -m eval.parse_cache --data data/train --workers 4
	uv run --group parsing python -m eval.parse_cache --data data/valid --workers 4
	uv run python -m eval.finetune --train data/train --valid data/valid --out data/finetune

finetune:
	uv run --group train mlx_lm.lora --config train/lora_qwen3_1.7b.yaml

# the trained adapter is published as a release asset (models/ is git-ignored)
ADAPTER_RELEASE ?= v0.2.0
fetch-adapter:
	gh release download $(ADAPTER_RELEASE) --pattern 'adapter*' --dir $(LOCAL_ADAPTER) --clobber

# held-out layout never seen in training (out-of-distribution test)
eval-data-ood:
	uv run python -m eval.generator --n 150 --seed 2001 --out data/test_boxed --layouts boxed --scan-rate 0.35 --prefix boxed
	uv run --group parsing python -m eval.parse_cache --data data/test_boxed --workers 4

serve-local:
	uv run --group train mlx_lm.server --model $(LOCAL_BASE) --adapter-path $(LOCAL_ADAPTER) --host 0.0.0.0 --port 8080

# worker on the host instead of Docker (Docling on Apple Silicon parses like the evaluation did):
# docker compose up -d db redis api && make serve-local && make worker-local
# SimpleWorker: no fork per job (fork + MPS is unsafe on macOS, and models stay loaded)
DB_PORT ?= $(or $(shell grep -E '^DB_PORT=' .env 2>/dev/null | cut -d= -f2),5432)

worker-local:
	DATABASE_URL=postgresql+psycopg://fatura:fatura@localhost:$(DB_PORT)/fatura REDIS_URL=redis://localhost:6379/0 \
		STORAGE_DIR=storage LOCAL_LLM_URL=http://localhost:8080 \
		uv run --group parsing rq worker --url redis://localhost:6379/0 \
		--worker-class rq.worker.SimpleWorker --with-scheduler invoices

eval-local:
	uv run --group parsing python -m eval.run_eval --data data/synthetic --provider local --local-api openai \
		--local-url http://localhost:8080 --local-mode plain --model default_model --workers 1
