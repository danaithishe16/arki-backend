"""HTTP routes for Identity. Contract: docs/api.md sections "Auth", "Me", "Users, roles, permissions".

Routers only translate HTTP <-> service calls: read cookies/headers, call the service, set cookies,
map models to response schemas. Every non-public route has `require_permission(...)` or `Current`.
"""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse

from app.core.client import client_info
from app.core.config import settings
from app.core.deps import ACCESS_COOKIE, DB, REFRESH_COOKIE, Current, CurrentUser, read_access_token
from app.core.errors import AppError
from app.core.pagination import Page, PageParams, page_params
from app.core.permissions import require_permission
from app.core.security import decode_access_token
from app.core.time import utcnow
from app.modules.identity import repository as repo
from app.modules.identity import service
from app.modules.identity.schemas import (
    AdminPasswordReset,
    AuditLogFilters,
    AuditLogOut,
    LoginHistoryOut,
    LoginRequest,
    LoginResponse,
    MeResponse,
    PasswordChangeRequest,
    PermissionKeysRequest,
    PermissionOut,
    ProfileUpdate,
    RefreshResponse,
    RevokeSessionRequest,
    RoleCreate,
    RoleOut,
    RoleUpdate,
    SessionOut,
    SetRolesRequest,
    UserCreate,
    UserIdsRequest,
    UserOut,
    UserUpdate,
    to_me,
    to_user_out,
)

router = APIRouter()
REFRESH_COOKIE_PATH = f"{settings.api_prefix}/public/auth"
ACCESS_SECONDS = settings.access_token_minutes * 60


def _set_auth_cookies(response: Response, tokens: service.IssuedTokens) -> None:
    response.set_cookie(
        ACCESS_COOKIE,
        tokens.access_token,
        max_age=ACCESS_SECONDS,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    # Without "remember this device" the refresh cookie is a browser-session cookie.
    max_age = int((tokens.refresh_expires_at - utcnow()).total_seconds()) if tokens.remember else None
    response.set_cookie(
        REFRESH_COOKIE,
        tokens.refresh_token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path=REFRESH_COOKIE_PATH,
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(
        ACCESS_COOKIE, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax"
    )
    response.delete_cookie(
        REFRESH_COOKIE, path=REFRESH_COOKIE_PATH, secure=settings.cookie_secure, httponly=True, samesite="lax"
    )


def _to_role_out(role, counts: dict) -> RoleOut:
    return RoleOut(
        id=role.id,
        name=role.name,
        description=role.description,
        redirect_url=role.redirect_url,
        is_system=role.is_system,
        is_default=role.is_default,
        permission_keys=role.permission_keys,
        user_count=counts.get(role.id, 0),
        created_at=role.created_at,
    )


async def _role_out(db, role) -> RoleOut:
    return _to_role_out(role, await repo.role_user_counts(db))


# ======================================================================================================
# Auth (public)
# ======================================================================================================
auth = APIRouter(prefix="/public/auth", tags=["Auth"])


@auth.post("/login", response_model=LoginResponse)
async def login(body: LoginRequest, request: Request, response: Response, db: DB) -> LoginResponse:
    """Log in with email or phone + password. Sets `arkiAccessToken` and `arkiRefreshToken` cookies.

    Errors: INVALID_CREDENTIALS (401), ACCOUNT_LOCKED (423), ACCOUNT_INACTIVE (403).
    """
    result = await service.login(db, body.login, body.password, body.remember_device, client_info(request))
    _set_auth_cookies(response, result.tokens)
    return LoginResponse(
        password_change_required=result.password_change_required,
        access_token_expires_in=ACCESS_SECONDS,
        user=to_me(result.user, result.permissions),
    )


@auth.post("/refresh", response_model=RefreshResponse)
async def refresh(request: Request, response: Response, db: DB) -> RefreshResponse | JSONResponse:
    """Rotate the refresh cookie and issue a new access cookie.

    Error: SESSION_EXPIRED (401), and both cookies are cleared.
    """
    try:
        tokens = await service.refresh(db, request.cookies.get(REFRESH_COOKIE), client_info(request))
    except AppError as exc:
        # Build the error response here: cookies set on `response` are lost when an exception is raised.
        failed = JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "details": exc.details},
        )
        _clear_auth_cookies(failed)
        return failed
    _set_auth_cookies(response, tokens)
    return RefreshResponse(access_token_expires_in=ACCESS_SECONDS)


@auth.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, db: DB) -> Response:
    """End this device's session and clear the cookies. Always succeeds."""
    session_id = None
    token = read_access_token(request)
    if token:
        try:
            session_id = UUID(decode_access_token(token)["session_id"])
        except Exception:  # an expired/invalid token still allows logout via the refresh cookie
            session_id = None
    await service.logout(db, request.cookies.get(REFRESH_COOKIE), session_id)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_auth_cookies(response)
    return response


# ======================================================================================================
# Me (any logged-in user)
# ======================================================================================================
me = APIRouter(prefix="/me", tags=["Me"])


@me.get("", response_model=MeResponse)
async def get_me(user: Current, db: DB) -> MeResponse:
    """The logged-in user's profile, roles and permission keys (use permissions to show/hide UI)."""
    return to_me(await service.get_user(db, user.id), user.permissions)


@me.get("/permissions", response_model=list[str])
async def my_permissions(user: Current) -> list[str]:
    return sorted(user.permissions)


@me.put("/profile", response_model=MeResponse)
async def update_profile(body: ProfileUpdate, user: Current, db: DB, request: Request) -> MeResponse:
    """Change own name, language or avatar. Email/phone changes need verification (planned)."""
    updated = await service.update_profile(db, user, body.model_dump(exclude_none=True), client_info(request))
    return to_me(updated, user.permissions)


@me.post("/security/password/change", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(body: PasswordChangeRequest, user: Current, db: DB, request: Request) -> None:
    """Change own password. Other devices are logged out; this one stays logged in.

    Errors: INVALID_PASSWORD (400), PASSWORD_POLICY (422), PASSWORD_REUSED (422).
    """
    await service.change_own_password(
        db, user, body.current_password, body.new_password, client_info(request)
    )


@me.get("/security/sessions", response_model=list[SessionOut])
async def my_sessions(user: Current, db: DB) -> list[SessionOut]:
    sessions = await repo.list_active_sessions(db, user.id)
    return [
        SessionOut.model_validate(s).model_copy(update={"is_current": s.id == user.session_id})
        for s in sessions
    ]


@me.post("/security/sessions/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_my_session(body: RevokeSessionRequest, user: Current, db: DB) -> None:
    """Log out one of your own devices."""
    session = await repo.get_session(db, body.session_id)
    if session is not None and session.user_id == user.id:
        await repo.revoke_sessions(db, session_id=session.id, reason="revoked_by_user")
        await db.commit()


@me.post("/security/sessions/revoke-all-others")
async def revoke_my_other_sessions(user: Current, db: DB) -> dict:
    count = await repo.revoke_sessions(
        db, user_id=user.id, reason="revoked_by_user", except_session_id=user.session_id
    )
    await db.commit()
    return {"revoked": count}


@me.get("/login-history", response_model=Page[LoginHistoryOut])
async def my_login_history(user: Current, db: DB, paging: PageParams = Depends(page_params)) -> Page:
    rows, total = await repo.list_login_history(db, user.id, paging.offset, paging.page_size)
    return Page(
        items=[LoginHistoryOut.model_validate(r) for r in rows],
        total=total,
        page=paging.page,
        page_size=paging.page_size,
    )


# ======================================================================================================
# Users (admin)
# ======================================================================================================
users = APIRouter(prefix="/users", tags=["Users"])


@users.get("", response_model=Page[UserOut])
async def list_users(
    db: DB,
    _: CurrentUser = Depends(require_permission("arki.identity.user.read")),
    paging: PageParams = Depends(page_params),
    q: str | None = Query(None, description="Search name, email or phone"),
    user_type: str | None = Query(None, pattern="^(staff|customer)$"),
    is_active: bool | None = None,
    role_id: UUID | None = None,
) -> Page:
    rows, total = await repo.list_users(
        db,
        q=q,
        user_type=user_type,
        is_active=is_active,
        role_id=role_id,
        offset=paging.offset,
        limit=paging.page_size,
    )
    return Page(
        items=[to_user_out(u) for u in rows], total=total, page=paging.page, page_size=paging.page_size
    )


@users.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.user.create")),
) -> UserOut:
    """Create a staff or customer account with a temporary password (must be changed at first login).

    Errors: USER_EXISTS (409), ROLE_NOT_FOUND (404), PRIVILEGE_ESCALATION (403), PASSWORD_POLICY (422).
    """
    return to_user_out(await service.create_user(db, actor, body, client_info(request)))


@users.get("/{user_id}", response_model=UserOut)
async def get_user(
    user_id: UUID, db: DB, _: CurrentUser = Depends(require_permission("arki.identity.user.read"))
) -> UserOut:
    return to_user_out(await service.get_user(db, user_id))


@users.put("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: UUID,
    body: UserUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.user.update")),
) -> UserOut:
    return to_user_out(await service.update_user(db, actor, user_id, body, client_info(request)))


@users.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.user.delete")),
) -> None:
    """Soft delete. Errors: CANNOT_CHANGE_SELF (409), LAST_SUPER_ADMIN (409)."""
    await service.delete_user(db, actor, user_id, client_info(request))


@users.post("/{user_id}/activate", response_model=UserOut)
async def activate_user(
    user_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.user.update")),
) -> UserOut:
    return to_user_out(await service.set_user_active(db, actor, user_id, True, client_info(request)))


@users.post("/{user_id}/deactivate", response_model=UserOut)
async def deactivate_user(
    user_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.user.update")),
) -> UserOut:
    """Block login and end all the user's sessions. Errors: CANNOT_CHANGE_SELF, LAST_SUPER_ADMIN (409)."""
    return to_user_out(await service.set_user_active(db, actor, user_id, False, client_info(request)))


@users.post("/{user_id}/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_user_password(
    user_id: UUID,
    body: AdminPasswordReset,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.user.update")),
) -> None:
    """Set a temporary password (user must change it) and log the user out everywhere."""
    await service.admin_reset_password(db, actor, user_id, body.new_password, client_info(request))


@users.get("/{user_id}/roles", response_model=UserOut)
async def get_user_roles(
    user_id: UUID, db: DB, _: CurrentUser = Depends(require_permission("arki.identity.user.read"))
) -> UserOut:
    return to_user_out(await service.get_user(db, user_id))


@users.put("/{user_id}/roles", response_model=UserOut)
async def set_user_roles(
    user_id: UUID,
    body: SetRolesRequest,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.role-permission.assign")),
) -> UserOut:
    """Replace the user's roles. Errors: ROLE_NOT_FOUND, PRIVILEGE_ESCALATION, LAST_SUPER_ADMIN."""
    return to_user_out(await service.set_user_roles(db, actor, user_id, body.role_ids, client_info(request)))


@users.post("/{user_id}/sessions/revoke")
async def revoke_user_sessions(
    user_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.session.revoke")),
) -> dict:
    return {"revoked": await service.revoke_user_sessions(db, actor, user_id, client_info(request))}


# ======================================================================================================
# Roles & permissions (admin)
# ======================================================================================================
roles = APIRouter(prefix="/roles", tags=["Roles"])


@roles.get("", response_model=list[RoleOut])
async def list_roles(db: DB, _: CurrentUser = Depends(require_permission("arki.identity.role.read"))) -> list:
    counts = await repo.role_user_counts(db)
    return [_to_role_out(r, counts) for r in await repo.list_roles(db)]


@roles.post("", response_model=RoleOut, status_code=status.HTTP_201_CREATED)
async def create_role(
    body: RoleCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.role.create")),
) -> RoleOut:
    """Errors: ROLE_EXISTS (409), UNKNOWN_PERMISSION (422), PRIVILEGE_ESCALATION (403)."""
    return await _role_out(db, await service.create_role(db, actor, body, client_info(request)))


@roles.get("/{role_id}", response_model=RoleOut)
async def get_role(
    role_id: UUID, db: DB, _: CurrentUser = Depends(require_permission("arki.identity.role.read"))
) -> RoleOut:
    return await _role_out(db, await service.get_role(db, role_id))


@roles.put("/{role_id}", response_model=RoleOut)
async def update_role(
    role_id: UUID,
    body: RoleUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.role.update")),
) -> RoleOut:
    return await _role_out(db, await service.update_role(db, actor, role_id, body, client_info(request)))


@roles.delete("/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_role(
    role_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.role.delete")),
) -> None:
    """Errors: SYSTEM_ROLE (409), ROLE_IN_USE (409)."""
    await service.delete_role(db, actor, role_id, client_info(request))


@roles.post("/{role_id}/permissions/assign", response_model=RoleOut)
async def assign_role_permissions(
    role_id: UUID,
    body: PermissionKeysRequest,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.role-permission.assign")),
) -> RoleOut:
    role = await service.assign_role_permissions(db, actor, role_id, body.keys, client_info(request))
    return await _role_out(db, role)


@roles.post("/{role_id}/permissions/remove", response_model=RoleOut)
async def remove_role_permissions(
    role_id: UUID,
    body: PermissionKeysRequest,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.role-permission.assign")),
) -> RoleOut:
    role = await service.remove_role_permissions(db, actor, role_id, body.keys, client_info(request))
    return await _role_out(db, role)


@roles.post("/{role_id}/users/assign", response_model=RoleOut)
async def assign_role_users(
    role_id: UUID,
    body: UserIdsRequest,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission("arki.identity.role-permission.assign")),
) -> RoleOut:
    role = await service.assign_role_users(db, actor, role_id, body.user_ids, client_info(request))
    return await _role_out(db, role)


permissions = APIRouter(tags=["Roles"])


@permissions.get("/permissions", response_model=list[PermissionOut])
async def list_permissions(
    db: DB,
    _: CurrentUser = Depends(require_permission("arki.identity.role.read")),
    include_deprecated: bool = False,
) -> list:
    """The permission catalogue, for the role editor."""
    return [PermissionOut.model_validate(p) for p in await repo.list_permissions(db, include_deprecated)]


@permissions.get("/audit-logs", response_model=Page[AuditLogOut], tags=["Audit"])
async def list_audit_logs(
    db: DB,
    _: CurrentUser = Depends(require_permission("arki.identity.audit-log.read")),
    paging: PageParams = Depends(page_params),
    entity: str | None = None,
    entity_id: str | None = None,
    actor_id: UUID | None = None,
    action: str | None = None,
    date_from: date | None = Query(None, description="From this day (UTC), inclusive"),
    date_to: date | None = Query(None, description="Up to the end of this day (UTC), inclusive"),
) -> Page:
    rows, total = await repo.list_audit_logs(
        db,
        entity=entity,
        entity_id=entity_id,
        actor_id=actor_id,
        action=action,
        date_from=date_from,
        date_to=date_to,
        offset=paging.offset,
        limit=paging.page_size,
    )
    names = await repo.user_names(db, (r.actor_id for r in rows))
    return Page(
        items=[
            AuditLogOut.model_validate(r).model_copy(update={"actor_name": names.get(r.actor_id)})
            for r in rows
        ],
        total=total,
        page=paging.page,
        page_size=paging.page_size,
    )


@permissions.get("/audit-logs/filters", response_model=AuditLogFilters, tags=["Audit"])
async def audit_log_filters(
    db: DB, _: CurrentUser = Depends(require_permission("arki.identity.audit-log.read"))
) -> AuditLogFilters:
    """Distinct entities and actions in the audit trail, sorted, for the filter drop-downs."""
    entities, actions = await repo.audit_filter_values(db)
    return AuditLogFilters(entities=entities, actions=actions)


for sub in (auth, me, users, roles, permissions):
    router.include_router(sub)
