# Arki backend

FastAPI + PostgreSQL API for the Arki Environmental Services platform: identity and role-based permissions,
customers and fiscal-year records, service requests, lab certificates, finance, website CMS, email/SMS
notifications and an AI assistant. One service (modular monolith); the website is in the separate `arki-frontend` repo.

**Status:** core (fiscal years, audit log, numbering) and identity (login, sessions, users, roles, permissions)
are live and tested. Everything else is scaffolded; see the build order in [docs/setup.md](docs/setup.md).

## Quick start

With `make` (Windows: `choco install make`; it uses `.venv` directly, no need to activate it):

```bash
copy .env.example .env                 # set POSTGRES_PORT/DATABASE_URL to 5433 if 5432 is taken
make venv install setup                # virtualenv, packages, database, migrations, permissions, services
make superadmin email=you@example.com first=First last=Last
make run                               # http://localhost:8000/api/v1/docs
make help                              # every command
```

Without `make`:

```bash
python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"
copy .env.example .env                 # set POSTGRES_PORT/DATABASE_URL to 5433 if 5432 is taken
docker compose up -d
alembic upgrade head
python -m app.cli sync-permissions
python -m app.cli seed-services
python -m app.cli create-superadmin --email you@example.com --first-name First --last-name Last
uvicorn app.main:app --reload          # http://localhost:8000/api/v1/docs
pytest
```

## Documentation

| Document | Contents |
| --- | --- |
| [CLAUDE.md](CLAUDE.md) | Rules and conventions for working in this repo |
| [docs/architecture.md](docs/architecture.md) | System design, code layout, modules, identity summary, fiscal years, deployment |
| [docs/customers.md](docs/customers.md) | Customers, duplicate check and merge, contacts, sites, assets, CSV import/export |
| [docs/services.md](docs/services.md) | Service catalogue, booking-form format and answer rules, prices and VAT, seed |
| [docs/identity.md](docs/identity.md) | Login, sessions, tokens, permissions, roles, safety rules, passwords, audit, frontend checklist |
| [docs/api.md](docs/api.md) | Every endpoint with permission, request/response and status (live / planned); error codes |
| [docs/database.md](docs/database.md) | Tables by schema (live / planned) |
| [docs/setup.md](docs/setup.md) | Local setup, first admin, migration checks, build order, production deployment |
