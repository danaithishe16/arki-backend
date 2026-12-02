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
copy .env.example .env             # Linux/macOS: cp .env.example .env   — then edit values
docker compose up -d               # postgres :5432, redis :6379, minio :9000/:9001, mailpit :8025
uvicorn app.main:app --reload      # API docs: http://localhost:8000/api/v1/docs
pytest
```

Already working: `/health`, `POST /api/v1/public/contact`, `GET /api/v1/me` (token check), error format,
settings, Argon2 + JWT helpers, `require_permission()`, Celery app, Alembic wiring, module folders.

## 3. Build order (each step: models → migration → repository → service → router → tests → docs)

| # | Step | Where | Done when |
| --- | --- | --- | --- |
| 1 | Core tables: `fiscal_years`, `audit_logs`, `number_sequences`; first migration | `app/db`, new `core` models | `alembic upgrade head` creates them |
| 2 | Identity: users, user_auth, roles, permissions (load `permissions-seed.json` on startup), user_roles, sessions, refresh_tokens, auth_tokens, login_history | `modules/identity` | Login, refresh, logout, me/permissions, users/roles CRUD with tests; seed super admin via CLI script |
| 3 | Replace the TODO in `core/deps.py`: validate session, load permissions into Redis cache | `core/deps.py` | 401 on revoked session, 403 on missing key |
| 4 | Services catalogue + versioned form schemas + price items | `modules/services` | Admin can define a service and its form |
| 5 | Customers, sites, assets; duplicate check; import/export | `modules/customers` | Customer history per fiscal year returns data |
| 6 | Service requests with simple status + history; public booking endpoint; jobs, teams, field sync | `modules/requests` | Status changes logged; technician can check in |
| 7 | Notifications: providers, events, templates, rules, outbox, Celery sender with retry/fallback | `modules/notifications`, `workers` | `request.created` sends SMS + email via mailpit |
| 8 | Lab: parameters, samples, results, certificates with QR + PDF | `modules/lab` | Public verify URL works |
| 9 | Finance: quotations, invoices, payments, fiscal-year close | `modules/finance` | Year close makes records read-only |
| 10 | CMS: pages/sections/menus/media/settings + `form_submissions` for contact | `modules/cms` | Website content served from API |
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
3. Set environment variables from `.env.example` (strong `JWT_SECRET`; real provider keys).
4. Run `alembic upgrade head`, then start the API (2+ replicas), one Celery worker and one Celery beat.
5. Configure daily off-site backups and monitoring (Sentry, Grafana).
