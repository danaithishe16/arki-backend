"""HTTP routes for AI assistant. Contract: docs/api.md. Protect every route with require_permission()."""

from fastapi import APIRouter

router = APIRouter(tags=["AI assistant"])
