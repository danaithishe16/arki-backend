# Arki backend - short commands for everyday work.
#
#   make help                       list every command
#   make migration m="add invoices" create migrations/versions/0004_add_invoices.py from the models
#
# Works on Windows (GNU make, e.g. `choco install make`) and on Linux/macOS. Every command uses the Python
# inside .venv, so you do not need to activate the virtualenv first. Run `make venv install` once.

ifeq ($(OS),Windows_NT)
SHELL := cmd.exe
PY := .venv\Scripts\python.exe
BOOTSTRAP_PY := python
else
PY := .venv/bin/python
BOOTSTRAP_PY := python3
endif

ALEMBIC := $(PY) -m alembic
CLI := $(PY) -m app.cli

.DEFAULT_GOAL := help
.PHONY: help venv install setup up down db logs run worker test lint format check \
	migration migrate migrate-check migrate-redo downgrade current history sql \
	sync-permissions seed superadmin

help: ## Show this list
	$(info Arki backend commands (run from the backend folder):)
	$(info)
	$(info   First time:  make venv install setup)
	$(info   Every day:   make db run)
	$(info)
	$(info   venv               create the .venv virtualenv)
	$(info   install            install the app and dev tools into .venv)
	$(info   setup              start the database, apply migrations, load permissions and services)
	$(info   up / down          start / stop all Docker services (postgres, redis, minio, mailpit))
	$(info   db                 start only PostgreSQL)
	$(info   logs               follow the PostgreSQL logs)
	$(info   run                start the API with reload: http://localhost:8000/api/v1/docs)
	$(info   worker             start the Celery worker)
	$(info)
	$(info   migration m="..."  create a new migration from the models (next number, Arki header))
	$(info   migrate            apply all migrations (alembic upgrade head))
	$(info   migrate-check      check the models and the database match)
	$(info   migrate-redo       undo the last migration and apply it again)
	$(info   downgrade          undo the last migration)
	$(info   current / history  show the database version / the list of migrations)
	$(info   sql                print the SQL of all migrations without running it)
	$(info)
	$(info   sync-permissions   load app/modules/identity/permissions-seed.json)
	$(info   seed               sync-permissions + the starting service catalogue)
	$(info   superadmin email=you@x.com first=First last=Last   create the first admin)
	$(info)
	$(info   test / lint / format / check   tests, ruff lint, ruff format, all checks before a commit)
	@cd .

# --- environment ---------------------------------------------------------------------------------------

venv: ## Create .venv
	$(BOOTSTRAP_PY) -m venv .venv

install: ## Install the app (editable) with dev tools
	$(PY) -m pip install --upgrade pip
	$(PY) -m pip install -e ".[dev]"

setup: db migrate seed ## Database + migrations + permissions + services

up: ## Start all Docker services
	docker compose up -d

down: ## Stop all Docker services (data is kept)
	docker compose down

db: ## Start only PostgreSQL
	docker compose up -d postgres

logs:
	docker compose logs -f postgres

run: ## API with auto-reload
	$(PY) -m uvicorn app.main:app --reload

worker:
	$(PY) -m celery -A app.workers.celery_app worker -l info

# --- quality -------------------------------------------------------------------------------------------

test:
	$(PY) -m pytest -q

lint:
	$(PY) -m ruff check .

format:
	$(PY) -m ruff format .
	$(PY) -m ruff check --fix .

check: ## Everything that must pass before a commit
	$(PY) -m ruff check .
	$(PY) -m ruff format --check .
	$(PY) -m pytest -q
	$(ALEMBIC) check

# --- migrations ----------------------------------------------------------------------------------------

migration: ## make migration m="describe the change"
	$(if $(m),,$(error Give a message: make migration m="add invoices table"))
	$(ALEMBIC) upgrade head
	$(ALEMBIC) revision --autogenerate -m "$(m)"

migrate:
	$(ALEMBIC) upgrade head

migrate-check:
	$(ALEMBIC) check

migrate-redo:
	$(ALEMBIC) downgrade -1
	$(ALEMBIC) upgrade head

downgrade:
	$(ALEMBIC) downgrade -1

current:
	$(ALEMBIC) current

history:
	$(ALEMBIC) history --verbose

sql:
	$(ALEMBIC) upgrade head --sql

# --- data ----------------------------------------------------------------------------------------------

sync-permissions:
	$(CLI) sync-permissions

seed: sync-permissions
	$(CLI) seed-services

superadmin: ## make superadmin email=you@x.com first=First last=Last
	$(if $(and $(email),$(first),$(last)),,$(error Usage: make superadmin email=you@x.com first=First last=Last))
	$(CLI) create-superadmin --email $(email) --first-name $(first) --last-name $(last)
