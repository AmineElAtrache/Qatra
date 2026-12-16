.PHONY: up down build logs api-test web-install migrate seed worker contract help

# Keep the local live-imagery credential mount on every stack operation.
# Without the override, `up` can recreate the API without Earth Engine auth.
COMPOSE = docker compose
ifneq ($(wildcard docker-compose.gee.yml),)
COMPOSE += -f docker-compose.yml -f docker-compose.gee.yml
endif

help:
	@echo "Qatra shortcuts"
	@echo "  make up           Start db, Redis, API, web"
	@echo "  make down         Stop stack"
	@echo "  make api-test     Run backend pytest"
	@echo "  make web-install  Install Next.js deps"
	@echo "  make migrate      Run Alembic migrations"
	@echo "  make seed         Load demo accounts, without a default plot"
	@echo "  make worker       Run daily job once (enqueue + drain)"
	@echo "  make contract     Show shared JSON contract path"

up:
	$(COMPOSE) up --build -d

down:
	$(COMPOSE) down

build:
	$(COMPOSE) build

logs:
	$(COMPOSE) logs -f api web

api-test:
	cd backend && python -m pytest -q

web-install:
	cd web && npm install

migrate:
	$(COMPOSE) exec api alembic upgrade head

seed:
	$(COMPOSE) exec api python -m app.workers.seed_ma001

worker:
	$(COMPOSE) exec api python -m app.workers.daily --once

contract:
	@echo docs/contract.json
