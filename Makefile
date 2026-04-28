.PHONY: dev dev-backend dev-frontend test test-backend test-frontend lint format migrate migration seed build

dev:
	docker compose up

dev-backend:
	cd backend && uv run uvicorn deckgen.main:app --reload --host 0.0.0.0 --port 8000

dev-frontend:
	cd frontend && pnpm dev

test: test-backend test-frontend

test-backend:
	cd backend && uv run pytest tests/unit/ -q

test-frontend:
	cd frontend && pnpm vitest run

lint:
	cd backend && uv run ruff check .
	cd frontend && pnpm eslint src/

format:
	cd backend && uv run ruff format .
	cd frontend && pnpm prettier --write src/

migrate:
	cd backend && uv run alembic upgrade head

migration:
	cd backend && uv run alembic revision --autogenerate -m "$(name)"

seed:
	cd backend && uv run python scripts/seed_default_theme.py

build:
	docker build -t deckgen-backend ./backend
	docker build -t deckgen-frontend ./frontend
