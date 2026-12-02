# Arki backend

FastAPI + PostgreSQL API for the Arki Environmental Services platform: identity and role-based permissions,
customers and fiscal-year records, service requests, lab certificates, finance, website CMS, email/SMS
notifications and an AI assistant. One service (modular monolith); the website is in the separate `arki-frontend` repo.

## Quick start

```bash
python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"
copy .env.example .env
docker compose up -d
uvicorn app.main:app --reload     # http://localhost:8000/api/v1/docs
pytest
```

## Documentation

| Document | Contents |
| --- | --- |
| [CLAUDE.md](CLAUDE.md) | Rules and conventions for working in this repo |
| [docs/architecture.md](docs/architecture.md) | System design, modules, identity, request status, notifications, AI, deployment |
| [docs/api.md](docs/api.md) | Every endpoint with permission and status (live / planned) |
| [docs/database.md](docs/database.md) | Tables by schema |
| [docs/setup.md](docs/setup.md) | Local setup, build order for the remaining modules, production deployment |
