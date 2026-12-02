"""HTTP routes for Lab. Contract: docs/api.md. Protect every route with require_permission()."""

from fastapi import APIRouter

router = APIRouter(tags=["Lab"])
