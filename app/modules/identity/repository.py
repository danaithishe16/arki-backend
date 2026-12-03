"""Database access for Identity. Only this layer builds SQLAlchemy queries; nothing here commits."""

from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.models import AuditLog
from app.core.time import utcnow
from app.modules.identity.models import (
    AuthSession,
    LoginHistory,
    PasswordHistory,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    User,
    UserRole,
)

# --- users -------------------------------------------------------------------------------------------


async def get_user(db: AsyncSession, user_id: UUID) -> User | None:
    return await db.scalar(select(User).where(User.id == user_id, User.deleted_at.is_(None)))


async def get_user_by_login(db: AsyncSession, login: str) -> User | None:
    """`login` is an email (contains "@", matched case-insensitively) or a phone number."""
    login = login.strip()
    condition = User.email == login.lower() if "@" in login else User.phone == login
    return await db.scalar(select(User).where(condition, User.deleted_at.is_(None)))


async def find_conflicting_user(
    db: AsyncSession, email: str | None, phone: str | None, exclude_id: UUID | None = None
) -> User | None:
    conditions = []
    if email:
        conditions.append(User.email == email)
    if phone:
        conditions.append(User.phone == phone)
    if not conditions:
        return None
    stmt = select(User).where(or_(*conditions), User.deleted_at.is_(None))
    if exclude_id is not None:
        stmt = stmt.where(User.id != exclude_id)
    return await db.scalar(stmt.limit(1))


async def list_users(
    db: AsyncSession,
    *,
    q: str | None,
    user_type: str | None,
    is_active: bool | None,
    role_id: UUID | None,
    offset: int,
    limit: int,
) -> tuple[Sequence[User], int]:
    stmt = select(User).where(User.deleted_at.is_(None))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                User.email.ilike(like),
                User.phone.ilike(like),
            )
        )
    if user_type:
        stmt = stmt.where(User.user_type == user_type)
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    if role_id is not None:
        stmt = stmt.where(User.id.in_(select(UserRole.user_id).where(UserRole.role_id == role_id)))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = (
        await db.scalars(stmt.order_by(User.created_at.desc(), User.id).offset(offset).limit(limit))
    ).all()
    return rows, total or 0


# --- access (roles -> permissions) ---------------------------------------------------------------------


def _active_link_conditions():
    return (
        UserRole.is_active.is_(True),
        or_(UserRole.expires_at.is_(None), UserRole.expires_at > utcnow()),
        Role.deleted_at.is_(None),
    )


async def load_access(db: AsyncSession, user_id: UUID) -> tuple[set[str], list[str]]:
    """Return (permission keys, role names) granted by the user's active, non-expired roles."""
    rows = (
        await db.execute(
            select(Role.name, Permission.key)
            .select_from(UserRole)
            .join(Role, Role.id == UserRole.role_id)
            .outerjoin(RolePermission, RolePermission.role_id == Role.id)
            .outerjoin(
                Permission,
                (Permission.id == RolePermission.permission_id) & Permission.is_deprecated.is_(False),
            )
            .where(UserRole.user_id == user_id, *_active_link_conditions())
        )
    ).all()
    permissions = {key for _, key in rows if key}
    roles = sorted({name for name, _ in rows})
    return permissions, roles


async def count_active_holders(db: AsyncSession, role_id: UUID, exclude_user_id: UUID | None = None) -> int:
    """Active, non-deleted users holding the role (used to protect the last Super Admin)."""
    stmt = (
        select(func.count(func.distinct(UserRole.user_id)))
        .select_from(UserRole)
        .join(Role, Role.id == UserRole.role_id)
        .join(User, User.id == UserRole.user_id)
        .where(
            UserRole.role_id == role_id,
            *_active_link_conditions(),
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    if exclude_user_id is not None:
        stmt = stmt.where(UserRole.user_id != exclude_user_id)
    return await db.scalar(stmt) or 0


# --- roles & permissions -------------------------------------------------------------------------------


async def get_role(db: AsyncSession, role_id: UUID) -> Role | None:
    return await db.scalar(select(Role).where(Role.id == role_id, Role.deleted_at.is_(None)))


async def get_role_by_name(db: AsyncSession, name: str) -> Role | None:
    return await db.scalar(
        select(Role).where(func.lower(Role.name) == name.strip().lower(), Role.deleted_at.is_(None))
    )


async def get_roles(db: AsyncSession, role_ids: Sequence[UUID]) -> list[Role]:
    if not role_ids:
        return []
    return list(
        (await db.scalars(select(Role).where(Role.id.in_(role_ids), Role.deleted_at.is_(None)))).all()
    )


async def list_roles(db: AsyncSession) -> Sequence[Role]:
    return (await db.scalars(select(Role).where(Role.deleted_at.is_(None)).order_by(Role.name))).all()


async def role_user_counts(db: AsyncSession) -> dict[UUID, int]:
    rows = (
        await db.execute(
            select(UserRole.role_id, func.count())
            .join(User, User.id == UserRole.user_id)
            .where(UserRole.is_active.is_(True), User.deleted_at.is_(None))
            .group_by(UserRole.role_id)
        )
    ).all()
    return {role_id: count for role_id, count in rows}


async def get_permissions_by_keys(db: AsyncSession, keys: Sequence[str]) -> list[Permission]:
    if not keys:
        return []
    return list((await db.scalars(select(Permission).where(Permission.key.in_(keys)))).all())


async def list_permissions(db: AsyncSession, include_deprecated: bool = False) -> Sequence[Permission]:
    stmt = select(Permission).order_by(Permission.key)
    if not include_deprecated:
        stmt = stmt.where(Permission.is_deprecated.is_(False))
    return (await db.scalars(stmt)).all()


# --- sessions & refresh tokens -------------------------------------------------------------------------


async def get_session(db: AsyncSession, session_id: UUID) -> AuthSession | None:
    return await db.get(AuthSession, session_id)


async def list_active_sessions(db: AsyncSession, user_id: UUID) -> Sequence[AuthSession]:
    return (
        await db.scalars(
            select(AuthSession)
            .where(
                AuthSession.user_id == user_id,
                AuthSession.status == "active",
                AuthSession.expires_at > utcnow(),
            )
            .order_by(AuthSession.last_seen_at.desc())
        )
    ).all()


async def get_refresh_token(db: AsyncSession, token_hash: str) -> RefreshToken | None:
    return await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))


async def revoke_sessions(
    db: AsyncSession,
    *,
    user_id: UUID | None = None,
    session_id: UUID | None = None,
    reason: str,
    except_session_id: UUID | None = None,
) -> int:
    """Revoke active sessions (one by id, or all of a user's) and their refresh tokens. Returns count."""
    now = utcnow()
    conditions = [AuthSession.status == "active"]
    if session_id is not None:
        conditions.append(AuthSession.id == session_id)
    if user_id is not None:
        conditions.append(AuthSession.user_id == user_id)
    if except_session_id is not None:
        conditions.append(AuthSession.id != except_session_id)
    ids = list((await db.scalars(select(AuthSession.id).where(*conditions))).all())
    if not ids:
        return 0
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.session_id.in_(ids), RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
        .execution_options(synchronize_session=False)
    )
    await db.execute(
        update(AuthSession)
        .where(AuthSession.id.in_(ids))
        .values(status="revoked", revoked_at=now, revoke_reason=reason)
        .execution_options(synchronize_session=False)
    )
    # Bulk updates bypass the identity map; make sure loaded objects are re-read.
    for obj in list(db.identity_map.values()):
        if isinstance(obj, AuthSession | RefreshToken):
            db.expire(obj)
    return len(ids)


# --- history -------------------------------------------------------------------------------------------


async def recent_password_hashes(db: AsyncSession, user_id: UUID, limit: int) -> list[str]:
    return list(
        (
            await db.scalars(
                select(PasswordHistory.password_hash)
                .where(PasswordHistory.user_id == user_id)
                .order_by(PasswordHistory.created_at.desc())
                .limit(limit)
            )
        ).all()
    )


async def list_login_history(
    db: AsyncSession, user_id: UUID, offset: int, limit: int
) -> tuple[Sequence[LoginHistory], int]:
    stmt = select(LoginHistory).where(LoginHistory.user_id == user_id)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = (await db.scalars(stmt.order_by(LoginHistory.at.desc()).offset(offset).limit(limit))).all()
    return rows, total or 0


async def list_audit_logs(
    db: AsyncSession,
    *,
    entity: str | None,
    entity_id: str | None,
    actor_id: UUID | None,
    action: str | None,
    date_from: date | None = None,
    date_to: date | None = None,
    offset: int,
    limit: int,
) -> tuple[Sequence[AuditLog], int]:
    """Newest first. `date_from` / `date_to` are inclusive UTC days of `at`."""
    stmt = select(AuditLog)
    if entity:
        stmt = stmt.where(AuditLog.entity == entity)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if actor_id is not None:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if date_from is not None:
        stmt = stmt.where(AuditLog.at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to is not None:
        stmt = stmt.where(AuditLog.at < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = (await db.scalars(stmt.order_by(AuditLog.at.desc()).offset(offset).limit(limit))).all()
    return rows, total or 0


async def audit_filter_values(db: AsyncSession) -> tuple[list[str], list[str]]:
    """Distinct `entity` and `action` values of the audit trail, sorted."""
    entities = (await db.scalars(select(AuditLog.entity).distinct().order_by(AuditLog.entity))).all()
    actions = (await db.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action))).all()
    return list(entities), list(actions)


async def user_names(db: AsyncSession, user_ids: Iterable[UUID | None]) -> dict[UUID, str]:
    """Map user ids to "First Last" in one query. Deleted users keep their name; unknown ids are left out."""
    ids = {i for i in user_ids if i is not None}
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.first_name, User.last_name).where(User.id.in_(ids)))
    return {r.id: f"{r.first_name} {r.last_name}".strip() for r in rows}
