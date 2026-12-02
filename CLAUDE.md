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
    `docs/database.md`; an architectural change updates `docs/architecture.md`.

## Conventions

- Python 3.12, type hints everywhere, Pydantic v2 schemas, SQLAlchemy 2.0 async.
- Base path `/api/v1`; unauthenticated routes live under `/api/v1/public/...`.
- Error body is always `{"code": "...", "message": "...", "details": {...}}` (`app/core/errors.py`).
- Tables: UUID primary key, `created_at/by`, `updated_at/by`, soft delete `deleted_at` (`EntityMixin`).
- List endpoints: `page`, `page_size`, `sort`, `q`, filters incl. `fiscal_year_id`; return `items`, `total`, `page`.
- Slow work (email, SMS, PDF, AI indexing, reminders) goes to Celery tasks in `app/workers/`; tasks must be idempotent.
- Auth cookies: `arkiAccessToken` (JWT, 10 min) and `arkiRefreshToken` (rotating, hashed in DB), httpOnly + Secure.
- Naming: snake_case Python, kebab-case permission resources (`service-request`), plural REST nouns.

## Commands

```bash
python -m venv .venv && .venv/Scripts/activate   # Windows (Linux/macOS: source .venv/bin/activate)
pip install -e ".[dev]"
docker compose up -d                 # postgres, redis, minio, mailpit
alembic upgrade head
uvicorn app.main:app --reload        # http://localhost:8000/api/v1/docs
pytest                               # tests
ruff check app tests && mypy app     # lint + types
celery -A app.workers.celery_app worker -l info
```

## Before you finish a change

- `pytest` and `ruff check` pass.
- Permission keys, docs and migrations are updated together with the code.
- Every new endpoint has a test for the allowed case and the 401/403 case.
