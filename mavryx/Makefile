.PHONY: install ui serve dev test lint benchmark benchmark-agnes docker check

install:
	pip install -e "backend[dev]"
	cd frontend && npm ci

ui:
	cd frontend && npm run build

serve: ui
	cd backend && uvicorn mavryx.api:create_app --factory --port 8000

# API on :8000 plus Vite dev server on :5173 (run in two terminals)
dev:
	cd backend && uvicorn mavryx.api:create_app --factory --port 8000 --reload

test:
	cd backend && python -m pytest -q

lint:
	cd backend && ruff check mavryx tests
	cd frontend && npm run typecheck

# 30 paired held-out seeds, checker mutation test, rule-baseline extraction
benchmark:
	cd backend && python -m mavryx.benchmark

# Same, plus Agnes extraction scoring (needs AGNES_API_KEY in .env)
benchmark-agnes:
	cd backend && python -m mavryx.benchmark --agnes

docker:
	docker compose up --build

check: lint test benchmark
