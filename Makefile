.PHONY: up down logs migrate seed test lint scenario sim-reset eval verify clean-room

COMPOSE := docker compose
UV := uv run

up:
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100

migrate:
	$(UV) alembic -c database/alembic.ini upgrade head

seed:
	$(UV) python -m memory.ingest

lint:
	$(UV) ruff check .
	$(UV) ruff format --check .

test:
	$(UV) pytest -v

scenario:
ifndef NAME
	$(error NAME is required, e.g. make scenario NAME=high_latency)
endif
	curl -fsS -X POST "http://127.0.0.1:8110/scenarios/$(NAME)/trigger" \
		-H "Authorization: Bearer $${SIM_CONTROLLER_TOKEN:-change-me-locally}" \
		-H "Content-Type: application/json"

sim-reset:
	curl -fsS -X POST "http://127.0.0.1:8110/reset" \
		-H "Authorization: Bearer $${SIM_CONTROLLER_TOKEN:-change-me-locally}"

eval:
	$(UV) python evaluation/run_eval.py $(if $(N),--limit $(N),)

verify:
ifndef DAY
	$(error DAY is required, e.g. make verify DAY=1)
endif
	bash scripts/verify_day.sh $(DAY)

clean-room:
	@echo "WARNING: This deletes all Docker Compose volumes and local database state!"
	$(COMPOSE) down -v
	bash scripts/clean_room_check.sh
