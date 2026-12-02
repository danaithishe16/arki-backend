"""HTTP routes for Services. Contract: docs/api.md. Protect every route with require_permission()."""

from fastapi import APIRouter

router = APIRouter(tags=["Services"])
