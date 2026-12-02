"""HTTP routes for Identity. Contract: docs/api.md section "Auth" and "Users & roles"."""
from fastapi import APIRouter, Depends

from app.core.deps import CurrentUser, get_current_user
from app.core.errors import AppError
from app.modules.identity.schemas import LoginRequest, MeResponse

router = APIRouter(tags=["Identity"])


@router.post("/public/auth/login")
async def login(body: LoginRequest) -> dict:
    # TODO(identity): verify credentials, lockout (5 tries / 15 min), MFA, create session,
    # set arkiAccessToken + arkiRefreshToken cookies. See docs/architecture.md "Identity".
    raise AppError("NOT_IMPLEMENTED", "Login is not implemented yet", 501)


@router.get("/me", response_model=MeResponse)
async def me(user: CurrentUser = Depends(get_current_user)) -> MeResponse:
    return MeResponse(id=user.id, user_type=user.user_type, permissions=sorted(user.permissions))
