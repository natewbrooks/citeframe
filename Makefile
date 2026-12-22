.PHONY: dev stop test-db check

dev:
	docker compose up --build -d --wait database backend frontend

stop:
	docker compose --profile test down

test-db:
	docker compose --profile test up -d --wait test-database

check:
	python scripts/check_private_artifacts.py
	uv run --project backend pytest backend/tests
	npm --prefix frontend ci
	npm --prefix frontend run build
