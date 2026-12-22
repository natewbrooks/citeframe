.PHONY: dev stop test-db test-unit test-integration check

dev:
	docker compose up --build -d --wait database backend frontend

stop:
	docker compose --profile test down

test-db:
	docker compose --profile test up -d --wait test-database

test-unit:
	uv run --project backend --frozen pytest backend/tests -m unit
	npm --prefix frontend run test:unit

test-integration: test-db
	docker compose --profile test run --build --rm backend-integration

check:
	python scripts/check_private_artifacts.py
	uv run --project backend --frozen pytest backend/tests -m unit
	npm --prefix frontend ci
	npm --prefix frontend run build
