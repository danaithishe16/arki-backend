# Architecture — Arki platform

The platform is two deployables: a **Next.js frontend** (separate repo, `arki-frontend`) and this
**FastAPI backend**, a single modular-monolith service backed by PostgreSQL, Redis, object storage and
Celery workers. All business logic lives in Python; Next.js only presents.

## System overview

```mermaid
flowchart TB
  subgraph Clients
    W[Public website<br/>visitors, AI chat]
    P[Customer portal]
    A[Admin back office]
    F[Field PWA<br/>technicians]
  end
  W & P & A & F --> N[Next.js frontend<br/>arki-frontend repo]
  N --> X[Nginx / Traefik<br/>TLS, routing, rate limits]
  X --> API
  subgraph API[FastAPI backend: one service, REST /api/v1]
    ID[Identity & RBAC]
    CU[Customers]
    SV[Services]
    RQ[Service requests]
    LB[Lab & certificates]
    FN[Finance]
    CM[Website CMS]
    NT[Notifications]
    AI[AI assistant]
    RP[Reports]
  end
  API --> PG[(PostgreSQL 16<br/>+ pgvector)]
  API --> RD[(Redis 7)]
  API --> S3[(MinIO / S3)]
  RD --> WK[Celery workers + beat]
  WK --> PG
  WK --> EXT[Email provider · SMS gateway · Claude API · Telebirr/Chapa · Maps]
  AI --> EXT
```

## Components

| Component | Responsibility |
| --- | --- |
| Next.js app (other repo) | Public website (static export today), later customer portal `(portal)`, admin `(admin)` and field PWA `/field` |
| FastAPI app | Routers per module, Pydantic schemas, service layer, repository layer; `require_permission()` on every protected route |
| Celery workers + beat | Notification dispatch and retries, reminders, recurring job generation, fiscal-year close, PDF/report export, AI document indexing |
| PostgreSQL 16 + pgvector | All data; JSONB for dynamic form answers and CMS blocks; vectors for AI retrieval |
| Redis 7 | Celery broker, cache, rate-limit counters, per-session permission cache, revoked tokens |
| MinIO / S3 | Photos, uploads, generated PDFs (private files served by signed URLs) |

## Code layout

```
app/
  main.py               FastAPI app, CORS, error handlers, router registration, /health
  cli.py                Admin commands: sync-permissions, seed-services, create-superadmin
  core/
    config.py           Settings from environment (.env)
    security.py         Argon2id hashing, password policy, JWT, opaque token helpers, lockout constants
    deps.py             get_db, get_current_user (token → session → user → permissions), DB / Current aliases
    permissions.py      require_permission(key) dependency
    errors.py           AppError (+ NotFound, Conflict, ...) and one JSON error shape, incl. validation errors
    models.py           core schema: fiscal_years, audit_logs, number_sequences
    fiscal.py           Ethiopian fiscal-year rules, get_or_create_fiscal_year, next_number
    audit.py            record_audit(...)
    pagination.py       Page[T] response + page/page_size params
    time.py             utcnow(), today_local() (Addis Ababa date), as_utc()
    client.py           ClientInfo (ip, user agent, client type) + client_info(request)
    phone.py            normalize_phone(): Ethiopian numbers to +251... (E.164)
  db/
    base.py             DeclarativeBase (naming convention), EntityMixin, JSONType
    session.py          async engine + session factory
    models.py           imports all models (for Alembic and tests)
  modules/<module>/
    router.py  schemas.py  service.py  repository.py  models.py
    (services also has forms.py: booking-form format + validate_answers, and services-seed.json)
  workers/
    celery_app.py  tasks.py
migrations/             Alembic (versions/0001_core_and_identity_tables.py, ...)
tests/                  pytest; conftest.py builds an in-memory SQLite DB per test
```

**Async rule:** models eager-load the relationships services use (`lazy="selectin"`), and new objects get
their collections set up front (`User(auth=UserAuth(), role_links=[])`), because lazy loading is not allowed
in async SQLAlchemy and fails with `MissingGreenlet`.

Modules: `identity`, `customers`, `services`, `requests`, `lab`, `finance`, `cms`, `notifications`, `ai`, `reports`.
A module may call another module's **service**, never its repository or models directly.

## Identity and access (modelled on HST identity-service, simplified)

**Status: live.** The full description is in [identity.md](identity.md). This section is the summary.

- **Accounts:**
  - Staff are created by an admin. The first Super Admin is created with the CLI.
  - Customers are created by staff today. Self sign-up with a phone/email OTP is planned.
  - `users` holds the profile; `user_auth` holds credentials and lockout state.
- **Authorisation:**
  - Permissions are seeded keys `arki.<module>.<resource>.<action>` (`app/modules/identity/permissions-seed.json`),
    synced with `python -m app.cli sync-permissions`.
  - Roles hold permissions; users hold roles, optionally with an expiry date.
  - No tenants, no branches, no scopes.
- **Check order (live):**
  1. A valid token, an active session and an active user.
  2. Any active, non-expired role assignment grants the key. Deprecated keys never count.
  3. Otherwise `403`.

  Permissions are read from the database on every request (one indexed join); a Redis cache can be added
  in `repository.load_access` if needed. The client-type and owner rules are planned; their columns already exist.
  The frontend reads `GET /me` or `/me/permissions` to hide menus, but the API always re-checks.
- **Sessions:**
  - Access JWT lasting 10 minutes (claims: `user_id`, `session_id`, `jti`, `user_type`).
  - Every request checks that the session is still active, so logout and revocation take effect at once.
  - Refresh token: stored hashed, rotated on every use, and any reuse is detected.
  - Length: 1 day, or 30 days with "remember device". Sessions that aren't remembered expire after 30 minutes idle.
- **Policies (live):**
  - Passwords: at least 8 characters with a letter and a digit; the last 5 cannot be reused; 90-day maximum age.
  - 5 failed logins → 15-minute lock.
  - Admin-set passwords must be changed at the next login.
- **Policies (planned, with OTP and reset flows):**
  - OTP valid 10 minutes, with its own 5-attempt / 15-minute lockout.
  - Password-reset link valid 30 minutes.
  - Email-verification link valid 24 hours.
- **Guards:**
  - No privilege escalation: you can only grant permissions you hold.
  - At least one active Super Admin must remain.
  - You cannot deactivate or delete yourself.
  - The system role is read-only.
  - Every admin change is written to `core.audit_logs`.
- **Default roles:** Super admin, General manager, Board member (read-only), Operations manager, Field supervisor,
  Field technician, Lab officer, Client relations / marketing, Finance officer, Finance manager, M&E officer,
  Content editor, Customer. Roles are data; admins can add more.

```mermaid
flowchart TD
  L[Enter email/phone + password] --> C{Credentials valid?}
  C -- no --> FAIL[Record failure; lock after 5] --> L
  C -- yes --> V{Active and verified?}
  V -- no --> OTP1[Verify by OTP or contact admin]
  V -- yes --> M{MFA required?}
  M -- yes --> OTP2[Enter OTP] --> P
  M -- no --> P{Password must change?}
  P -- yes --> NP[Set new password] --> S
  P -- no --> S[Create session, issue tokens] --> R[Open role landing page]
```

## Customers, services and requests

- A **customer** (individual, business, government, NGO/donor) has contacts, **sites**, and **assets**
  (tanks, wells, pipelines, treatment units). Service history is kept per asset. **Live** (step 5): see
  [customers.md](customers.md).
- A **service** is configuration: name (EN/AM), category, recurring flag, a versioned **form schema** (JSONB)
  and price items. Adding a service needs no code change. **Live** (step 4): see [services.md](services.md).
- A **service request** stores the customer, site, service, form answers (validated against the schema version it
  was created with), `fiscal_year_id`, and a single **status**:

| Status | Meaning | Changed by |
| --- | --- | --- |
| `new` | Submitted by customer, staff or AI assistant | System |
| `scheduled` | Date, team and vehicle assigned | Operations |
| `completed` | Job done; report, certificate and invoice issued | Operations or technician |
| `cancelled` | Cancelled with a reason | Customer or operations |

Every status change is written to `request_status_history` and can trigger notification rules.
Quotations and invoices are separate documents linked to the request. Recurring services keep a
`next_due_date` per asset and generate reminders.

```mermaid
sequenceDiagram
  actor C as Customer
  participant S as System
  participant O as Operations
  participant F as Field team
  participant L as Lab & finance
  C->>S: Book service (web, portal, AI)
  S-->>C: SMS + email with reference (status new)
  O->>C: Quotation
  C->>S: Accept quotation
  O->>S: Schedule team (status scheduled)
  S-->>C: Date, time, team contact
  F->>S: Check-in, checklist, photos, samples
  L->>S: Results, certificate (QR), invoice (status completed)
  C->>S: Pay, rate
  S->>S: Set next due date, plan reminders
```

## Notifications (email and SMS)

Modelled on HST communication-service and completed: provider configs (credentials encrypted with key version,
primary + fallback), event catalogue, versioned templates (EN/AM, `{{placeholders}}`), **rules per service and event**
(channel, template, recipients, timing, quiet hours), customer preferences, and a full notification log.
Flow: module raises event (outbox row in same transaction) → rules matched → recipients resolved → template rendered →
log row `queued` with idempotency key → Celery sends, retries 1/5/30 min then fallback provider → delivery reports update log.

## Website CMS

Pages built from JSON section blocks, menus, media, site settings, news, team, partners, testimonials, FAQ,
downloads, SEO and announcements; draft → preview → publish with versions. On publish the backend calls the
frontend revalidation webhook (when the frontend moves from static export to server rendering). The current
website's contact form posts to `POST /api/v1/public/contact`.

## AI assistant

One AI module serves three modes: website assistant (anonymous), customer assistant, staff copilot.
Flow: `POST /ai/chat` (SSE) → load user + permissions → retrieve knowledge chunks (pgvector) → call Claude with
only the tools the user may use → tool calls run service functions as that user → write actions need confirmation →
answer streamed with sources; conversation, tool calls and token cost logged. Guardrails: permission-scoped tools,
no raw SQL, rate and token limits, human handover to Client Relations.

## Fiscal years

**Status:** fiscal years and numbering are live (`app/core/fiscal.py`); year-end close is planned with Finance.

- `core.fiscal_years` stores name, start, end and status (`open` / `closed` / `archived`).
- A year runs from 8 July to 7 July (Hamle 1 to Sene 30) and is named after its Gregorian start year: `FY2026/27`.
- `get_or_create_fiscal_year(db, date)` returns the year for a business date, creating it the first time it
  is needed. Business records store its `fiscal_year_id` and never change it.
- `next_number(db, doc_type, prefix, date)` gives `REQ-2026-00001`, `INV-2026-00001`, and so on:
  - one counter per document type and fiscal year, restarting at 1 each year;
  - the counter row is locked (`SELECT … FOR UPDATE`), so concurrent requests never get the same number.
- Planned:
  - Year-end close: flags open items, makes the year read-only and stores a KPI snapshot.
  - Dates shown in the Gregorian or Ethiopian calendar, per user.

## Non-functional targets

| Attribute | Target |
| --- | --- |
| Availability | 99.5% monthly |
| API latency | p95 < 300 ms |
| Year-1 capacity | 500 concurrent users, 50,000 customers, 200,000 requests |
| Backup | Daily full + WAL archiving; RPO 15 min, RTO 4 h |
| Security | OWASP ASVS L2; Ethiopia Personal Data Protection Proclamation 1321/2024 |
| Tests | 80% backend coverage; 401/403 test per protected endpoint |

## Deployment

| Environment | Setup |
| --- | --- |
| Development | `docker compose up -d` (postgres, redis, minio, mailpit) + `uvicorn --reload` |
| Staging | Same Docker image as production, anonymised data |
| Production | 2+ API containers, 1–2 workers + beat, managed/replicated PostgreSQL, daily off-site backups, Sentry + Grafana |

CI: lint, types, tests on every merge request → build image → `alembic upgrade head` → deploy to staging → production on approval.
