.PHONY: dev stop test-db test-unit test-integration migrate check api-contract api-check e2e

dev:
	docker compose up --build -d --wait database backend frontend

migrate:
	docker compose exec backend alembic -c /app/alembic.ini upgrade head

stop:
	docker compose --profile test down

test-db:
	docker compose --profile test up -d --wait test-database

test-unit:
	uv run --project backend --frozen pytest backend/tests -m unit
	npm --prefix frontend run test:unit

test-integration: test-db
	docker compose --profile test run --build --rm backend-integration

api-contract:
	cd backend && uv run --frozen python -m app.contract
	npm --prefix frontend run api:types

api-check:
	cd backend && uv run --frozen python -m app.contract --check
	npm --prefix frontend run api:check

check:
	python scripts/check_private_artifacts.py
	uv run --no-project --with-requirements requirements-fixtures.txt python -m unittest discover -s tests
	uv run --project backend --frozen ruff check --isolated --select E4,E7,E9,F,I backend/app backend/tests backend/alembic
	uv run --project backend --frozen ruff format --isolated --check backend/app backend/tests backend/alembic
	uv run --project backend --frozen pytest backend/tests -m unit
	npm --prefix frontend ci
	$(MAKE) api-check
	npm --prefix frontend run typecheck
	npm --prefix frontend run test:unit
	npm --prefix frontend run test:integration
	npm --prefix frontend run build

e2e:
	npm --prefix frontend ci
	npm --prefix frontend exec -- playwright install chromium
	e2e/run.sh demo
	e2e/run.sh visitor
	e2e/run.sh default
