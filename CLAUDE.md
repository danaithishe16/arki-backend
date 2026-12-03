# CLAUDE.md — Arki backend (FastAPI)

Rules for Claude (and humans) working in this repository. Read this first, then `docs/architecture.md` and `docs/api.md`.

## What this is

The API for the Arki Environmental Services platform: identity and RBAC, customers, service requests,
lab results and certificates, finance, website CMS, email/SMS notifications and an AI assistant.
The website lives in a separate repo (`arki-frontend`) and calls this API over HTTP.

## Hard rules

1. **One service.** This is a single FastAPI application (modular monolith). Do not split it into
   microservices, add a message bus between services, or create a second deployable API.
2. **No workflow engine.** A service request has one `status` field: `new`, `scheduled`, `completed`,
   `cancelled`. Do not add workflow stages, stage tables, approval chains or a state-machine library.
3. **Single company.** No multi-tenancy: no `tenant_id`, sub-tenants or tenant databases.
4. **Roles and permissions only.** Access = the user's roles → the permissions those roles hold.
   No branches, regions, scopes or scope trees. Customers additionally act on records they own.
5. **Every protected route declares its permission** with
   `Depends(require_permission("arki.<module>.<resource>.<action>"))`. Deny by default.
   New keys go into `app/modules/identity/permissions-seed.json` in the same change.
6. **Layers:** `router.py` → `service.py` → `repository.py`. Routers never touch the DB session directly;
   repositories hold all SQLAlchemy queries; business rules live in services.
7. **Schema changes only via Alembic** (`alembic revision --autogenerate -m "..."`), never by hand in a live DB.
8. **Fiscal year:** every service request, quotation, invoice and payment stores `fiscal_year_id`
   set from its business date (Ethiopian FY 8 July – 7 July, configurable). Never change it after creation.
9. **Secrets** only from environment variables (`app/core/config.py`). Never commit `.env`, keys or tokens.
10. **AI assistant** tools call service-layer functions with the signed-in user's permissions. The model
    never gets raw SQL or more access than the user. Write actions need a user confirmation step.
11. **Keep docs in sync:** a new or changed endpoint updates `docs/api.md`; a new table updates
    `docs/database.md`; an architectural change updates `docs/architecture.md`; identity behaviour changes
    update `docs/identity.md`. Mark endpoints/tables **live** only when they exist and are tested.
12. **Identity safety rules stay on:** no privilege escalation (grant only what you hold), keep at least one
    active Super Admin, never store or log passwords/tokens (hashes only), audit every admin change with
    `record_audit` in the same transaction. Do not weaken lockout, rotation or session checks.
13. **Async SQLAlchemy:** never rely on lazy loading. Use `lazy="selectin"` on relationships services read,
    and initialise collections on new objects (`User(auth=UserAuth(), role_links=[])`) before flushing.

## Conventions

- Python 3.12, type hints everywhere, Pydantic v2 schemas, SQLAlchemy 2.0 async.
- Base path `/api/v1`; unauthenticated routes live under `/api/v1/public/...`.
- Error body is always `{"code": "...", "message": "...", "details": {...}}` (`app/core/errors.py`).
- Tables: UUID primary key, `created_at/by`, `updated_at/by`, soft delete `deleted_at` (`EntityMixin`).
- List endpoints: `Depends(page_params)` → `page`, `page_size` (≤100), plus `q` and filters incl. `fiscal_year_id`;
  return `Page[T]` = `items`, `total`, `page`, `page_size` (`app/core/pagination.py`).
- Router dependencies: `db: DB` and `user: Current` (aliases in `app/core/deps.py`); services raise `AppError`
  subclasses (`NotFound`, `Conflict`, ...) with a stable `code` listed in `docs/api.md` "Errors".
- Services commit; repositories never commit. Pass `ClientInfo` (ip, user agent, client type; `app/core/client.py`, built by `client_info(request)`) for audit rows.
- Document numbers: `app.core.fiscal.next_number(...)`; fiscal year: `get_or_create_fiscal_year(...)`.
- Slow work (email, SMS, PDF, AI indexing, reminders) goes to Celery tasks in `app/workers/`; tasks must be idempotent.
- Auth cookies: `arkiAccessToken` (JWT, 10 min) and `arkiRefreshToken` (rotating, hashed in DB), httpOnly + Secure.
- Naming: snake_case Python, kebab-case permission resources (`service-request`), plural REST nouns.

## Commands

`make help` lists the short versions (`make run`, `make test`, `make check`, `make migration m="..."`,
`make migrate`, `make migrate-check`, `make migrate-redo`, `make seed`). The underlying commands:

```bash
python -m venv .venv && .venv/Scripts/activate   # Windows (Linux/macOS: source .venv/bin/activate)
pip install -e ".[dev]"
docker compose up -d                 # postgres, redis, minio, mailpit (POSTGRES_PORT=5433 if 5432 is taken)
alembic upgrade head
python -m app.cli sync-permissions   # after adding keys to permissions-seed.json
python -m app.cli seed-services      # starting service catalogue (idempotent)
python -m app.cli create-superadmin --email ... --first-name ... --last-name ...
uvicorn app.main:app --reload        # http://localhost:8000/api/v1/docs
pytest                               # tests (in-memory SQLite, no Docker needed)
ruff check . && ruff format .        # lint + format
celery -A app.workers.celery_app worker -l info
```

## Tests

- `tests/conftest.py` gives each test a fresh in-memory SQLite database (PostgreSQL schemas mapped away with
  `schema_translate_map`) and fixtures: `db` (session), `client` (httpx AsyncClient), `admin` (client logged
  in as a Super Admin). Use `make_client()` + `login(...)` for a second user.
- Model types must work on both PostgreSQL and SQLite: use `sqlalchemy.Uuid`, `JSONType` (`app/db/base.py`).
- SQLite does not prove migrations: after model changes run `alembic upgrade head` and `alembic check`
  against the Docker PostgreSQL (docs/setup.md "Check migrations against PostgreSQL").

## Before you finish a change

- `pytest`, `ruff check .` and `ruff format --check .` pass.
- Permission keys, docs and migrations are updated together with the code; `alembic check` is clean.
- Every new endpoint has a test for the allowed case and the 401/403 case.
