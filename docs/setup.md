# Setup and build guide

What is in place, how to run it, and the order to build the rest of the proposal.

## 1. Prerequisites

- Python 3.12, Git, Docker Desktop
- Node.js 20+ (only for the frontend repo)
- An Anthropic API key (AI assistant), SMS provider account (Ethio Telecom / Safaricom / Africa's Talking / GeezSMS),
  email provider (SMTP, SES or SendGrid) — needed from step 5 onward

## 2. Run the backend locally

```bash
git clone https://github.com/danaithishe16/arki-backend.git
cd arki-backend
python -m venv .venv
.venv\Scripts\activate            # Windows   (Linux/macOS: source .venv/bin/activate)
pip install -e ".[dev]"
copy .env.example .env             # Linux/macOS: cp .env.example .env   — then edit values (see below)
docker compose up -d               # postgres, redis :6379, minio :9000/:9001, mailpit :8025
alembic upgrade head               # create the tables
python -m app.cli sync-permissions # load the permission catalogue (49 keys) + Super Admin role
python -m app.cli seed-services    # the 4 website services with their booking forms (safe to re-run)
python -m app.cli create-superadmin --email you@example.com --first-name First --last-name Last
                                   # prompts for the password (8+ chars, a letter and a digit)
uvicorn app.main:app --reload      # API docs: http://localhost:8000/api/v1/docs
pytest
```

**Port 5432 already in use?** If PostgreSQL is installed on your computer (this machine has PostgreSQL 18 as a
Windows service), the Docker database cannot use 5432. In `.env` set:

```
POSTGRES_PORT=5433
DATABASE_URL=postgresql+asyncpg://arki:arki@localhost:5433/arki
```

`docker compose` reads `POSTGRES_PORT` from `.env`, and the app reads `DATABASE_URL`.

**Cookies on http://localhost:** keep `COOKIE_SECURE=false` in `.env` for local development; production must
use `true` (the default) with HTTPS. Set `JWT_SECRET` to a long random value, for example the output of
`python -c "import secrets; print(secrets.token_urlsafe(48))"`.

**Try it in Swagger:**
1. Open http://localhost:8000/api/v1/docs.
2. Call `POST /public/auth/login` with your admin email and password.
3. The browser now holds the cookies, so `GET /me`, `/users` and `/roles` work from the same page.

### What is working now

| Area | Live |
| --- | --- |
| System | `/health`, error format (incl. validation errors), settings, CORS |
| Core | `fiscal_years`, `audit_logs`, `number_sequences`; fiscal-year and numbering helpers; audit helper; pagination |
| Identity | Login with lockout, refresh rotation with reuse detection, logout, sessions, `/me`, profile, password change, login history, users and roles management, permission catalogue, audit log, CLI bootstrap; see [identity.md](identity.md) |
| Services | Catalogue CRUD, versioned booking forms with answer checking, price items with VAT, public catalogue `/public/services`, seed command; see [services.md](services.md) |
| Customers | Customers with system codes, phone normalising, duplicate check and merge, contacts, sites, assets, CSV export and import; see [customers.md](customers.md) |
| CMS | Website sections with draft / publish / versions, preview, public `/public/site-content`, media library served at `/media`, contact form stored in an inbox with honeypot and rate limit; see [cms.md](cms.md) |
| Service requests | Website booking `/public/service-requests` (lead customer, honeypot, rate limit), staff create / list / counts / edit, status moves new → scheduled → completed or cancelled, assignment to a staff user, notes and timeline; see [requests.md](requests.md) |
| Plumbing | Celery app, Alembic (`0001_core_and_identity_tables`, `0002_services_tables`, `0003_customers_tables`, `0004_cms_tables`, `0005_requests_tables`), Docker image |

### Check migrations against PostgreSQL

Unit tests use SQLite. After changing models, make the migration yourself and check it on the real database:

```bash
make migration m="add invoices table"   # = alembic upgrade head + alembic revision --autogenerate -m "..."
                                         # writes migrations/versions/0004_add_invoices_table.py
make migrate                             # alembic upgrade head
make migrate-check                       # "No new upgrade operations detected" = models and DB match
make migrate-redo                        # downgrade -1 then upgrade head: downgrade() works
```

What `migrations/env.py` and `migrations/script.py.mako` do for you:

- **Numbering**: the new file gets the next number (`0004`, `0005`, ...) instead of a random id.
- **Header**: every new migration starts with the Arki logo and the checklist above.
- **New schemas**: a table in a schema that does not exist yet gets `CREATE SCHEMA IF NOT EXISTS ...` at the top
  of `upgrade()` and `DROP SCHEMA IF EXISTS ...` at the end of `downgrade()` (as `0001`-`0003` do by hand).
- **Nothing changed**: no empty file is written.

Always read the generated file before committing: autogenerate does not see renamed columns (it drops and adds
them, losing data), partial-index details or data changes. Fix those by hand.

Full command list: `make help`. `make` on Windows: `choco install make` (installed on this machine).

## 3. Build order (each step: models → migration → repository → service → router → tests → docs)

| # | Step | Where | Done when |
| --- | --- | --- | --- |
| 1 | ✅ Core tables: `fiscal_years`, `audit_logs`, `number_sequences`; first migration | `app/core` | Done: `alembic upgrade head` creates them |
| 2 | ✅ Identity: users, user_auth, roles, permissions (synced by `python -m app.cli sync-permissions`), user_roles, sessions, refresh_tokens, login_history, password_history | `modules/identity` | Done: login, refresh, logout, me, users and roles management, CLI bootstrap, 29 tests |
| 3 | ✅ `core/deps.py` checks the session and loads permissions on every request | `core/deps.py` | Done: 401 on a revoked session, 403 on a missing key |
| 3b | Identity extras: customer sign-up, OTP login, email verification, forgot password (`auth_tokens`), MFA, enforcing `must_change_password` in the API, login rate limit | `modules/identity` | Needs notifications (step 7) for sending OTPs and links; see identity.md section 10 |
| 4 | ✅ Services catalogue + versioned form schemas + price items | `modules/services` | Done: CRUD, form versions, answer checker, prices, public catalogue, seed, 12 tests |
| 5 | ✅ Customers, sites, assets; duplicate check; import/export | `modules/customers` | Done: CRUD, numbering, duplicates and merge, contacts, sites, assets, CSV, 24 tests. Customer history per fiscal year comes with step 6 (it needs requests) |
| 6 | Service requests with simple status + history; public booking endpoint; jobs, teams, field sync | `modules/requests` | First part done: requests, status, assignment, timeline, website booking, 15 tests. Next: teams, jobs (technician check-in), attachments, recurrence, customer history |
| 7 | Notifications: providers, events, templates, rules, outbox, Celery sender with retry/fallback | `modules/notifications`, `workers` | `request.created` sends SMS + email via mailpit |
| 8 | Lab: parameters, samples, results, certificates with QR + PDF | `modules/lab` | Public verify URL works |
| 9 | Finance: quotations, invoices, payments, fiscal-year close | `modules/finance` | Year close makes records read-only |
| 10 | ✅ CMS (first part): website sections with draft/publish/versions, media library, contact inbox (`form_submissions`). Pages, menus, settings later | `modules/cms` | Done: website content served from `/public/site-content`, 15 tests; see [cms.md](cms.md) |
| 11 | AI: knowledge base (pgvector), chat with SSE, permission-scoped tools | `modules/ai` | Website assistant answers from FAQ with sources |
| 12 | Reports and dashboards | `modules/reports` | Dashboard by fiscal year |
| 13 | Hardening: rate limits, Sentry, CI pipeline, backups, pen test | repo-wide | Checklist in architecture.md met |

## 4. Connect the current website to the API

The website (repo `arki-frontend`) is a static export. Its contact form posts to `formEndpoint` in
`components/arki-site.tsx` (currently empty = opens the email app). To use this API:

1. Deploy the backend and add the website origin to `CORS_ORIGINS`.
2. In the frontend set `formEndpoint` to `https://<api-host>/api/v1/public/contact`.
3. Rebuild and redeploy the frontend.

## 5. Production deployment (summary)

1. Build the Docker image (`Dockerfile`), push to a registry.
2. Provision PostgreSQL 16 with pgvector, Redis 7, S3-compatible storage, and a reverse proxy with TLS.
3. Set environment variables from `.env.example`:
   - a strong `JWT_SECRET`;
   - `COOKIE_SECURE=true`;
   - `CORS_ORIGINS` set to the real frontend origins;
   - real provider keys.
4. Run `alembic upgrade head` and `python -m app.cli sync-permissions` on every deploy. The first time only,
   also run `python -m app.cli create-superadmin ...`. Then start the API (2+ replicas), one Celery worker
   and one Celery beat. Behind a reverse proxy, run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy ip>`,
   so login history and audit rows record the real client IP.
5. Configure daily off-site backups and monitoring (Sentry, Grafana).
