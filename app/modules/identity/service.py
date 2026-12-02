"""Business logic for Identity. Routers call these functions; they call the repository and commit.

Rules implemented here are described in docs/identity.md:
login + lockout, sessions, refresh-token rotation with reuse detection, password policy/history,
privilege-escalation guard, last-Super-Admin guard, audit trail, permission catalogue sync.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.audit import record_audit
from app.core.config import settings
from app.core.deps import CurrentUser
from app.core.errors import AppError, Conflict, NotFound
from app.core.time import as_utc, utcnow
from app.modules.identity import repository as repo
from app.modules.identity.models import (
    AuthSession,
    LoginHistory,
    PasswordHistory,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    User,
    UserAuth,
    UserRole,
)
from app.modules.identity.schemas import RoleCreate, RoleUpdate, UserCreate, UserUpdate

SUPER_ADMIN_ROLE = "Super Admin"
SEED_FILE = Path(__file__).with_name("permissions-seed.json")
CLIENT_TYPES = {"web", "portal", "admin", "field", "mobile"}


@dataclass
class ClientInfo:
    """Where a request came from; stored on sessions, login history and audit rows."""

    ip: str | None = None
    user_agent: str | None = None
    client_type: str = "web"


@dataclass
class IssuedTokens:
    access_token: str
    refresh_token: str
    refresh_expires_at: datetime
    remember: bool


@dataclass
class LoginResult:
    user: User
    session: AuthSession
    tokens: IssuedTokens
    permissions: set[str]
    password_change_required: bool


def _invalid_credentials() -> AppError:
    return AppError("INVALID_CREDENTIALS", "Wrong email/phone or password", 401)


def _session_expired() -> AppError:
    return AppError("SESSION_EXPIRED", "Your session has ended. Please log in again.", 401)


_dummy_hash: str | None = None


async def _burn_password_check(password: str) -> None:
    """Spend the same time as a real check so response time does not reveal whether an account exists."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = await security.hash_password_async("arki-dummy-password-1")
    await security.verify_password_async(password, _dummy_hash)


def _record_login(db: AsyncSession, user: User | None, login: str, reason: str, client: ClientInfo) -> None:
    db.add(
        LoginHistory(
            user_id=user.id if user else None,
            login=login[:255],
            success=reason == "success",
            reason=reason,
            ip=client.ip,
            user_agent=(client.user_agent or "")[:255] or None,
            client_type=client.client_type,
        )
    )


# --- login / refresh / logout --------------------------------------------------------------------------


async def login(
    db: AsyncSession, login: str, password: str, remember: bool, client: ClientInfo
) -> LoginResult:
    now = utcnow()
    user = await repo.get_user_by_login(db, login)

    if user is None or user.auth is None or not user.auth.password_hash:
        await _burn_password_check(password)
        _record_login(db, user, login, "invalid_credentials", client)
        await db.commit()
        raise _invalid_credentials()

    auth = user.auth
    lockout_end = as_utc(auth.lockout_end)
    if lockout_end and lockout_end > now:
        _record_login(db, user, login, "locked", client)
        await db.commit()
        raise AppError(
            "ACCOUNT_LOCKED",
            "Too many failed attempts. Try again later.",
            423,
            {"locked_until": lockout_end.isoformat()},
        )

    if not await security.verify_password_async(password, auth.password_hash):
        auth.access_failed_count += 1
        if auth.access_failed_count >= security.MAX_FAILED_LOGINS:
            auth.access_failed_count = 0
            auth.lockout_end = now + timedelta(minutes=security.LOCKOUT_MINUTES)
            _record_login(db, user, login, "locked", client)
            await db.commit()
            raise AppError(
                "ACCOUNT_LOCKED",
                "Too many failed attempts. Try again later.",
                423,
                {"locked_until": auth.lockout_end.isoformat()},
            )
        _record_login(db, user, login, "invalid_credentials", client)
        await db.commit()
        raise _invalid_credentials()

    # Only reveal "inactive" after the correct password, so it cannot be used to probe accounts.
    if not user.is_active:
        _record_login(db, user, login, "inactive", client)
        await db.commit()
        raise AppError("ACCOUNT_INACTIVE", "This account is deactivated. Contact Arki.", 403)

    auth.access_failed_count = 0
    auth.lockout_end = None
    auth.last_login_at = now
    session, tokens = await _start_session(db, user, remember, client)
    _record_login(db, user, login, "success", client)
    await db.commit()

    permissions, _ = await repo.load_access(db, user.id)
    last_change = as_utc(auth.last_password_change_at)
    expired = last_change is not None and last_change < now - timedelta(days=security.PASSWORD_MAX_AGE_DAYS)
    return LoginResult(
        user=user,
        session=session,
        tokens=tokens,
        permissions=permissions,
        password_change_required=auth.must_change_password or expired,
    )


async def _start_session(
    db: AsyncSession, user: User, remember: bool, client: ClientInfo
) -> tuple[AuthSession, IssuedTokens]:
    now = utcnow()
    days = settings.refresh_token_remember_days if remember else settings.refresh_token_days
    session = AuthSession(
        user_id=user.id,
        device=(client.user_agent or "")[:255] or None,
        ip=client.ip,
        client_type=client.client_type,
        remember=remember,
        last_seen_at=now,
        expires_at=now + timedelta(days=days),
    )
    db.add(session)
    await db.flush()
    refresh, refresh_hash = security.new_opaque_token()
    db.add(
        RefreshToken(
            session_id=session.id, token_hash=refresh_hash, expires_at=session.expires_at, ip=client.ip
        )
    )
    access = security.create_access_token(user.id, session.id, {"user_type": user.user_type})
    return session, IssuedTokens(access, refresh, session.expires_at, remember)


async def refresh(db: AsyncSession, refresh_token: str | None, client: ClientInfo) -> IssuedTokens:
    """Exchange a refresh token for a new access token and a new refresh token (rotation)."""
    if not refresh_token:
        raise _session_expired()
    now = utcnow()
    token = await repo.get_refresh_token(db, security.hash_token(refresh_token))
    if token is None:
        raise _session_expired()
    session = await repo.get_session(db, token.session_id)

    if token.revoked_at is not None:
        revoked_at = as_utc(token.revoked_at)
        grace = timedelta(seconds=settings.refresh_reuse_grace_seconds)
        # A rotated token used again outside the grace window means it was copied: end the session.
        if (
            token.replaced_by_id is not None
            and revoked_at
            and now - revoked_at > grace
            and session is not None
        ):
            await repo.revoke_sessions(db, session_id=session.id, reason="refresh_token_reuse")
            await db.commit()
        raise _session_expired()

    if (
        session is None
        or session.status != "active"
        or as_utc(session.expires_at) <= now
        or as_utc(token.expires_at) <= now
    ):
        raise _session_expired()

    idle_limit = timedelta(minutes=settings.session_idle_minutes)
    if not session.remember and as_utc(session.last_seen_at) < now - idle_limit:
        await repo.revoke_sessions(db, session_id=session.id, reason="idle_timeout")
        await db.commit()
        raise _session_expired()

    user = await repo.get_user(db, session.user_id)
    if user is None or not user.is_active:
        await repo.revoke_sessions(db, session_id=session.id, reason="user_inactive")
        await db.commit()
        raise _session_expired()

    new_token, new_hash = security.new_opaque_token()
    replacement = RefreshToken(
        session_id=session.id, token_hash=new_hash, expires_at=session.expires_at, ip=client.ip
    )
    db.add(replacement)
    await db.flush()
    token.revoked_at = now
    token.replaced_by_id = replacement.id
    session.last_seen_at = now
    access = security.create_access_token(user.id, session.id, {"user_type": user.user_type})
    await db.commit()
    return IssuedTokens(access, new_token, as_utc(session.expires_at), session.remember)


async def logout(db: AsyncSession, refresh_token: str | None, session_id: UUID | None) -> None:
    """End the session identified by the refresh token or, failing that, by the access token's session."""
    target = None
    if refresh_token:
        token = await repo.get_refresh_token(db, security.hash_token(refresh_token))
        target = token.session_id if token else None
    target = target or session_id
    if target is not None:
        await repo.revoke_sessions(db, session_id=target, reason="logout")
        await db.commit()


# --- passwords -----------------------------------------------------------------------------------------


async def _set_password(db: AsyncSession, user: User, new_password: str, *, must_change: bool) -> None:
    errors = security.password_policy_errors(new_password, email=user.email, phone=user.phone)
    if errors:
        raise AppError("PASSWORD_POLICY", "Password does not meet the policy", 422, {"rules": errors})
    for old_hash in await repo.recent_password_hashes(db, user.id, security.PASSWORD_HISTORY):
        if await security.verify_password_async(new_password, old_hash):
            raise AppError(
                "PASSWORD_REUSED",
                f"Choose a password you have not used in your last {security.PASSWORD_HISTORY}",
                422,
            )
    new_hash = await security.hash_password_async(new_password)
    if user.auth is None:
        user.auth = UserAuth()
    user.auth.password_hash = new_hash
    user.auth.last_password_change_at = utcnow()
    user.auth.must_change_password = must_change
    user.auth.access_failed_count = 0
    user.auth.lockout_end = None
    db.add(PasswordHistory(user_id=user.id, password_hash=new_hash))


async def change_own_password(
    db: AsyncSession, actor: CurrentUser, current_password: str, new_password: str, client: ClientInfo
) -> None:
    """Change the caller's password and log out their other devices."""
    user = await _get_user_or_404(db, actor.id)
    if (
        not user.auth
        or not user.auth.password_hash
        or not await security.verify_password_async(current_password, user.auth.password_hash)
    ):
        raise AppError("INVALID_PASSWORD", "Current password is wrong", 400)
    await _set_password(db, user, new_password, must_change=False)
    await repo.revoke_sessions(
        db, user_id=user.id, reason="password_changed", except_session_id=actor.session_id
    )
    await record_audit(
        db, actor_id=actor.id, action="auth.password_change", entity="user", entity_id=user.id, ip=client.ip
    )
    await db.commit()


# --- profile -------------------------------------------------------------------------------------------


async def update_profile(db: AsyncSession, actor: CurrentUser, changes: dict, client: ClientInfo) -> User:
    user = await _get_user_or_404(db, actor.id)
    before = {k: getattr(user, k) for k in changes}
    for key, value in changes.items():
        setattr(user, key, value)
    user.updated_by = actor.id
    await record_audit(
        db,
        actor_id=actor.id,
        action="user.profile_update",
        entity="user",
        entity_id=user.id,
        before=before,
        after=changes,
        ip=client.ip,
    )
    await db.commit()
    return user


# --- guards --------------------------------------------------------------------------------------------


def _ensure_can_grant(actor: CurrentUser, keys: set[str]) -> None:
    """Privilege-escalation guard: you can only grant permissions you hold yourself."""
    missing = keys - actor.permissions
    if missing:
        raise AppError(
            "PRIVILEGE_ESCALATION",
            "You cannot grant permissions you do not have",
            403,
            {"permissions": sorted(missing)},
        )


async def _ensure_not_last_super_admin(db: AsyncSession, user: User) -> None:
    super_admin = await repo.get_role_by_name(db, SUPER_ADMIN_ROLE)
    if super_admin is None or super_admin.id not in {r.id for r in user.active_roles}:
        return
    if await repo.count_active_holders(db, super_admin.id, exclude_user_id=user.id) == 0:
        raise Conflict("LAST_SUPER_ADMIN", "At least one active Super Admin must remain")


async def _get_user_or_404(db: AsyncSession, user_id: UUID) -> User:
    user = await repo.get_user(db, user_id)
    if user is None:
        raise NotFound("User")
    return user


async def _get_role_or_404(db: AsyncSession, role_id: UUID) -> Role:
    role = await repo.get_role(db, role_id)
    if role is None:
        raise NotFound("Role")
    return role


async def _resolve_roles(db: AsyncSession, role_ids: list[UUID], actor: CurrentUser) -> list[Role]:
    roles = await repo.get_roles(db, list(dict.fromkeys(role_ids)))
    missing = set(role_ids) - {r.id for r in roles}
    if missing:
        raise AppError(
            "ROLE_NOT_FOUND", "Some roles do not exist", 404, {"role_ids": sorted(map(str, missing))}
        )
    for role in roles:
        _ensure_can_grant(actor, set(role.permission_keys))
    return roles


async def _resolve_permissions(db: AsyncSession, keys: list[str], actor: CurrentUser) -> list[Permission]:
    unique = list(dict.fromkeys(keys))
    found = [p for p in await repo.get_permissions_by_keys(db, unique) if not p.is_deprecated]
    unknown = set(unique) - {p.key for p in found}
    if unknown:
        raise AppError(
            "UNKNOWN_PERMISSION",
            "Unknown or deprecated permission keys",
            422,
            {"permissions": sorted(unknown)},
        )
    _ensure_can_grant(actor, set(unique))
    return found


def _user_snapshot(user: User) -> dict:
    return {
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "phone": user.phone,
        "user_type": user.user_type,
        "language": user.language,
        "is_active": user.is_active,
        "roles": sorted(r.name for r in user.active_roles),
    }


# --- users (admin) -------------------------------------------------------------------------------------


async def create_user(db: AsyncSession, actor: CurrentUser, data: UserCreate, client: ClientInfo) -> User:
    email = data.email.lower() if data.email else None
    if await repo.find_conflicting_user(db, email, data.phone):
        raise Conflict("USER_EXISTS", "A user with this email or phone already exists")
    roles = await _resolve_roles(db, data.role_ids, actor)
    user = User(
        first_name=data.first_name.strip(),
        last_name=data.last_name.strip(),
        email=email,
        phone=data.phone,
        user_type=data.user_type,
        language=data.language,
        created_by=actor.id,
        auth=UserAuth(),
        role_links=[],  # set up-front: new objects must never lazy-load (async)
    )
    db.add(user)
    await db.flush()
    await _set_password(db, user, data.password, must_change=True)
    for role in roles:
        user.role_links.append(UserRole(role=role, assigned_by=actor.id))
    await db.flush()
    await record_audit(
        db,
        actor_id=actor.id,
        action="user.create",
        entity="user",
        entity_id=user.id,
        after=_user_snapshot(user),
        ip=client.ip,
    )
    await db.commit()
    return user


async def get_user(db: AsyncSession, user_id: UUID) -> User:
    return await _get_user_or_404(db, user_id)


async def update_user(
    db: AsyncSession, actor: CurrentUser, user_id: UUID, data: UserUpdate, client: ClientInfo
) -> User:
    user = await _get_user_or_404(db, user_id)
    changes = data.model_dump(exclude_unset=True)
    for required in ("first_name", "last_name", "language"):  # these cannot be cleared
        if required in changes and changes[required] is None:
            changes.pop(required)
    if "email" in changes and changes["email"]:
        changes["email"] = changes["email"].lower()
    if ("email" in changes or "phone" in changes) and await repo.find_conflicting_user(
        db, changes.get("email"), changes.get("phone"), exclude_id=user.id
    ):
        raise Conflict("USER_EXISTS", "A user with this email or phone already exists")
    new_email = changes.get("email", user.email)
    new_phone = changes.get("phone", user.phone)
    if not new_email and not new_phone:
        raise AppError("VALIDATION_ERROR", "Email or phone is required", 422)
    before = {k: getattr(user, k) for k in changes}
    for key, value in changes.items():
        setattr(user, key, value)
    user.updated_by = actor.id
    await record_audit(
        db,
        actor_id=actor.id,
        action="user.update",
        entity="user",
        entity_id=user.id,
        before=before,
        after=changes,
        ip=client.ip,
    )
    await db.commit()
    return user


async def set_user_active(
    db: AsyncSession, actor: CurrentUser, user_id: UUID, active: bool, client: ClientInfo
) -> User:
    user = await _get_user_or_404(db, user_id)
    if user.id == actor.id:
        raise Conflict("CANNOT_CHANGE_SELF", "You cannot activate or deactivate your own account")
    if not active:
        await _ensure_not_last_super_admin(db, user)
    user.is_active = active
    user.updated_by = actor.id
    if not active:
        await repo.revoke_sessions(db, user_id=user.id, reason="user_deactivated")
    await record_audit(
        db,
        actor_id=actor.id,
        action="user.activate" if active else "user.deactivate",
        entity="user",
        entity_id=user.id,
        ip=client.ip,
    )
    await db.commit()
    return user


async def delete_user(db: AsyncSession, actor: CurrentUser, user_id: UUID, client: ClientInfo) -> None:
    """Soft delete: the row stays for history; email/phone become free for a new account."""
    user = await _get_user_or_404(db, user_id)
    if user.id == actor.id:
        raise Conflict("CANNOT_CHANGE_SELF", "You cannot delete your own account")
    await _ensure_not_last_super_admin(db, user)
    before = _user_snapshot(user)
    user.deleted_at = utcnow()
    user.is_active = False
    user.updated_by = actor.id
    await repo.revoke_sessions(db, user_id=user.id, reason="user_deleted")
    await record_audit(
        db,
        actor_id=actor.id,
        action="user.delete",
        entity="user",
        entity_id=user.id,
        before=before,
        ip=client.ip,
    )
    await db.commit()


async def admin_reset_password(
    db: AsyncSession, actor: CurrentUser, user_id: UUID, new_password: str, client: ClientInfo
) -> None:
    """Set a temporary password; the user must change it at next login. Logs the user out everywhere."""
    user = await _get_user_or_404(db, user_id)
    await _set_password(db, user, new_password, must_change=True)
    await repo.revoke_sessions(db, user_id=user.id, reason="password_reset")
    await record_audit(
        db, actor_id=actor.id, action="user.password_reset", entity="user", entity_id=user.id, ip=client.ip
    )
    await db.commit()


async def set_user_roles(
    db: AsyncSession, actor: CurrentUser, user_id: UUID, role_ids: list[UUID], client: ClientInfo
) -> User:
    """Replace the user's roles with exactly `role_ids`."""
    user = await _get_user_or_404(db, user_id)
    wanted = {r.id: r for r in await _resolve_roles(db, role_ids, actor)}
    before = sorted(r.name for r in user.active_roles)

    super_admin = await repo.get_role_by_name(db, SUPER_ADMIN_ROLE)
    if super_admin and super_admin.id not in wanted:
        await _ensure_not_last_super_admin(db, user)

    for link in list(user.role_links):
        if link.role_id not in wanted:
            user.role_links.remove(link)
        else:
            link.is_active = True
            link.expires_at = None
    existing = {link.role_id for link in user.role_links}
    for role_id, role in wanted.items():
        if role_id not in existing:
            user.role_links.append(UserRole(role=role, assigned_by=actor.id))
    await db.flush()
    await record_audit(
        db,
        actor_id=actor.id,
        action="user.roles_set",
        entity="user",
        entity_id=user.id,
        before={"roles": before},
        after={"roles": sorted(r.name for r in wanted.values())},
        ip=client.ip,
    )
    await db.commit()
    await db.refresh(user, ["role_links"])
    return user


async def revoke_user_sessions(
    db: AsyncSession, actor: CurrentUser, user_id: UUID, client: ClientInfo
) -> int:
    user = await _get_user_or_404(db, user_id)
    count = await repo.revoke_sessions(db, user_id=user.id, reason="revoked_by_admin")
    await record_audit(
        db,
        actor_id=actor.id,
        action="user.sessions_revoke",
        entity="user",
        entity_id=user.id,
        after={"revoked": count},
        ip=client.ip,
    )
    await db.commit()
    return count


# --- roles (admin) -------------------------------------------------------------------------------------


async def create_role(db: AsyncSession, actor: CurrentUser, data: RoleCreate, client: ClientInfo) -> Role:
    if await repo.get_role_by_name(db, data.name):
        raise Conflict("ROLE_EXISTS", "A role with this name already exists")
    permissions = await _resolve_permissions(db, data.permission_keys, actor)
    role = Role(
        name=data.name.strip(),
        description=data.description,
        redirect_url=data.redirect_url,
        created_by=actor.id,
    )
    role.permission_links = [RolePermission(permission=p) for p in permissions]
    db.add(role)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor.id,
        action="role.create",
        entity="role",
        entity_id=role.id,
        after={"name": role.name, "permissions": role.permission_keys},
        ip=client.ip,
    )
    await db.commit()
    return role


async def get_role(db: AsyncSession, role_id: UUID) -> Role:
    return await _get_role_or_404(db, role_id)


async def update_role(
    db: AsyncSession, actor: CurrentUser, role_id: UUID, data: RoleUpdate, client: ClientInfo
) -> Role:
    role = await _get_role_or_404(db, role_id)
    changes = data.model_dump(exclude_unset=True)
    if "name" in changes:
        if role.is_system and changes["name"] != role.name:
            raise Conflict("SYSTEM_ROLE", "System roles cannot be renamed")
        other = await repo.get_role_by_name(db, changes["name"])
        if other and other.id != role.id:
            raise Conflict("ROLE_EXISTS", "A role with this name already exists")
    before = {k: getattr(role, k) for k in changes}
    for key, value in changes.items():
        setattr(role, key, value)
    role.updated_by = actor.id
    await record_audit(
        db,
        actor_id=actor.id,
        action="role.update",
        entity="role",
        entity_id=role.id,
        before=before,
        after=changes,
        ip=client.ip,
    )
    await db.commit()
    return role


async def delete_role(db: AsyncSession, actor: CurrentUser, role_id: UUID, client: ClientInfo) -> None:
    role = await _get_role_or_404(db, role_id)
    if role.is_system:
        raise Conflict("SYSTEM_ROLE", "System roles cannot be deleted")
    users = (await repo.role_user_counts(db)).get(role.id, 0)
    if users:
        raise Conflict("ROLE_IN_USE", "Remove this role from all users first", {"user_count": users})
    role.deleted_at = utcnow()
    role.updated_by = actor.id
    await record_audit(
        db,
        actor_id=actor.id,
        action="role.delete",
        entity="role",
        entity_id=role.id,
        before={"name": role.name, "permissions": role.permission_keys},
        ip=client.ip,
    )
    await db.commit()


async def assign_role_permissions(
    db: AsyncSession, actor: CurrentUser, role_id: UUID, keys: list[str], client: ClientInfo
) -> Role:
    role = await _get_role_or_404(db, role_id)
    if role.is_system:
        raise Conflict("SYSTEM_ROLE", "System role permissions are managed automatically")
    permissions = await _resolve_permissions(db, keys, actor)
    existing = {link.permission_id for link in role.permission_links}
    added = [p for p in permissions if p.id not in existing]
    for permission in added:
        role.permission_links.append(RolePermission(permission=permission))
    await db.flush()
    await record_audit(
        db,
        actor_id=actor.id,
        action="role.permissions_assign",
        entity="role",
        entity_id=role.id,
        after={"added": sorted(p.key for p in added)},
        ip=client.ip,
    )
    await db.commit()
    return role


async def remove_role_permissions(
    db: AsyncSession, actor: CurrentUser, role_id: UUID, keys: list[str], client: ClientInfo
) -> Role:
    role = await _get_role_or_404(db, role_id)
    if role.is_system:
        raise Conflict("SYSTEM_ROLE", "System role permissions are managed automatically")
    remove = set(keys)
    removed = [link for link in role.permission_links if link.permission.key in remove]
    for link in removed:
        role.permission_links.remove(link)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor.id,
        action="role.permissions_remove",
        entity="role",
        entity_id=role.id,
        before={"removed": sorted(link.permission.key for link in removed)},
        ip=client.ip,
    )
    await db.commit()
    return role


async def assign_role_users(
    db: AsyncSession, actor: CurrentUser, role_id: UUID, user_ids: list[UUID], client: ClientInfo
) -> Role:
    role = await _get_role_or_404(db, role_id)
    _ensure_can_grant(actor, set(role.permission_keys))
    users = [await _get_user_or_404(db, uid) for uid in dict.fromkeys(user_ids)]
    for user in users:
        link = next((lk for lk in user.role_links if lk.role_id == role.id), None)
        if link is None:
            user.role_links.append(UserRole(role=role, assigned_by=actor.id))
        else:
            link.is_active, link.expires_at = True, None
    await db.flush()
    await record_audit(
        db,
        actor_id=actor.id,
        action="role.users_assign",
        entity="role",
        entity_id=role.id,
        after={"user_ids": [str(u.id) for u in users]},
        ip=client.ip,
    )
    await db.commit()
    return role


# --- seed / bootstrap ----------------------------------------------------------------------------------


def load_seed_keys() -> list[str]:
    keys = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    for key in keys:
        parts = key.split(".")
        if len(parts) != 4 or parts[0] != "arki":
            raise ValueError(f"Invalid permission key {key!r}; expected arki.<module>.<resource>.<action>")
    return keys


async def sync_permissions(db: AsyncSession) -> dict[str, int]:
    """Make the permission catalogue match permissions-seed.json and give Super Admin every permission.

    New keys are inserted, keys no longer in the seed are marked deprecated (never deleted), keys that come
    back are un-deprecated. Safe to run on every deploy. Commits.
    """
    seed = load_seed_keys()
    existing = {p.key: p for p in await repo.list_permissions(db, include_deprecated=True)}
    added = deprecated = 0
    for key in seed:
        permission = existing.get(key)
        if permission is None:
            _, module, resource, action = key.split(".")
            db.add(Permission(key=key, module=module, resource=resource, action=action))
            added += 1
        elif permission.is_deprecated:
            permission.is_deprecated = False
    seed_set = set(seed)
    for key, permission in existing.items():
        if key not in seed_set and not permission.is_deprecated:
            permission.is_deprecated = True
            deprecated += 1
    await db.flush()

    role = await repo.get_role_by_name(db, SUPER_ADMIN_ROLE)
    if role is None:
        role = Role(
            name=SUPER_ADMIN_ROLE,
            description="Full access. Managed by the system.",
            is_system=True,
            permission_links=[],
        )
        db.add(role)
    active = [p for p in await repo.list_permissions(db) if not p.is_deprecated]
    have = {link.permission_id for link in role.permission_links}
    for permission in active:
        if permission.id not in have:
            role.permission_links.append(RolePermission(permission=permission))
    await db.commit()
    return {"total": len(active), "added": added, "deprecated": deprecated}


async def create_super_admin(
    db: AsyncSession, *, email: str, password: str, first_name: str, last_name: str, phone: str | None = None
) -> User:
    """Bootstrap the first administrator (CLI: `python -m app.cli create-superadmin`). Commits."""
    await sync_permissions(db)
    email = email.strip().lower()
    if await repo.find_conflicting_user(db, email, phone):
        raise Conflict("USER_EXISTS", "A user with this email or phone already exists")
    role = await repo.get_role_by_name(db, SUPER_ADMIN_ROLE)
    assert role is not None
    user = User(
        first_name=first_name,
        last_name=last_name,
        email=email,
        phone=phone,
        user_type="staff",
        auth=UserAuth(email_confirmed=True),
        role_links=[],
    )
    db.add(user)
    await db.flush()
    await _set_password(db, user, password, must_change=False)
    user.role_links.append(UserRole(role=role))
    await db.flush()
    await record_audit(
        db,
        actor_id=None,
        action="user.create_super_admin",
        entity="user",
        entity_id=user.id,
        after=_user_snapshot(user),
    )
    await db.commit()
    return user
