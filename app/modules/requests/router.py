"""HTTP routes for Service requests. Contract: docs/api.md. Protect every route with require_permission()."""

from fastapi import APIRouter

router = APIRouter(tags=["Service requests"])
