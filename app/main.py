"""Arki platform API: one FastAPI application (modular monolith)."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.core.errors import register_error_handlers
from app.modules.ai.router import router as ai_router
from app.modules.cms.router import router as cms_router
from app.modules.customers.router import router as customers_router
from app.modules.finance.router import router as finance_router
from app.modules.identity.router import router as identity_router
from app.modules.lab.router import router as lab_router
from app.modules.notifications.router import router as notifications_router
from app.modules.reports.router import router as reports_router
from app.modules.requests.router import router as requests_router
from app.modules.services.router import router as services_router

ROUTERS = [
    identity_router,
    customers_router,
    services_router,
    requests_router,
    lab_router,
    finance_router,
    cms_router,
    notifications_router,
    ai_router,
    reports_router,
]


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        docs_url=f"{settings.api_prefix}/docs",
        openapi_url=f"{settings.api_prefix}/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_error_handlers(app)

    @app.get("/health", tags=["System"])
    async def health() -> dict:
        return {"status": "ok"}

    for router in ROUTERS:
        app.include_router(router, prefix=settings.api_prefix)

    # CMS media library: uploaded images, public, outside the API prefix (docs/cms.md "Media").
    Path(settings.media_dir).mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=settings.media_dir), name="media")
    return app


app = create_app()
