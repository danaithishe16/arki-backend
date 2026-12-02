"""SQLAlchemy models for Identity (schema `identity`): users, credentials, roles, permissions, sessions,
refresh tokens, login history and password history.

Column meanings: docs/database.md ("identity"); behaviour: docs/identity.md.
Planned for later steps (not created yet): `auth_tokens` (OTP / email verification / password reset)
and `mfa_methods`.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.time import as_utc, utcnow
from app.db.base import Base, EntityMixin, JSONType

SCHEMA = "identity"
_NOT_DELETED = text("deleted_at IS NULL")


class User(Base, EntityMixin):
    """A person who can log in: Arki staff or a customer (`user_type`). Email and phone are both optional,
    but at least one is required; each is unique among non-deleted users. Emails are stored lowercase."""

    __tablename__ = "users"
    __table_args__ = (
        Index(
            "uq_users_email_active",
            "email",
            unique=True,
            postgresql_where=_NOT_DELETED,
            sqlite_where=_NOT_DELETED,
        ),
        Index(
            "uq_users_phone_active",
            "phone",
            unique=True,
            postgresql_where=_NOT_DELETED,
            sqlite_where=_NOT_DELETED,
        ),
        {"schema": SCHEMA},
    )

    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(32))
    user_type: Mapped[str] = mapped_column(String(20), default="staff")  # staff | customer
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    language: Mapped[str] = mapped_column(String(5), default="en")  # en | am
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    auth: Mapped["UserAuth"] = relationship(
        back_populates="user", uselist=False, lazy="selectin", cascade="all, delete-orphan"
    )
    role_links: Mapped[list["UserRole"]] = relationship(
        back_populates="user",
        lazy="selectin",
        cascade="all, delete-orphan",
        foreign_keys="UserRole.user_id",
    )

    @property
    def active_roles(self) -> list["Role"]:
        """Roles that currently grant access: active link, not expired, role not deleted.

        Must match the filter in `repository.load_access`, so the roles shown equal the permissions granted.
        """
        now = utcnow()
        return [
            link.role
            for link in self.role_links
            if link.is_active
            and (link.expires_at is None or as_utc(link.expires_at) > now)
            and link.role.deleted_at is None
        ]


class UserAuth(Base):
    """Credentials and login state, one row per user (kept apart from the profile)."""

    __tablename__ = "user_auth"
    __table_args__ = {"schema": SCHEMA}

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identity.users.id", ondelete="CASCADE"), primary_key=True
    )
    password_hash: Mapped[str | None] = mapped_column(String(255))  # null = passwordless (OTP) customer
    email_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    phone_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    lockout_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    access_failed_count: Mapped[int] = mapped_column(Integer, default=0)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_password_change_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped[User] = relationship(back_populates="auth")


class Role(Base, EntityMixin):
    """A named set of permissions. `is_system` roles (Super Admin) are managed by the seed and cannot be
    renamed, deleted or edited by hand. `is_default` marks the role given to self-registered customers."""

    __tablename__ = "roles"
    __table_args__ = (
        Index(
            "uq_roles_name_active",
            "name",
            unique=True,
            postgresql_where=_NOT_DELETED,
            sqlite_where=_NOT_DELETED,
        ),
        {"schema": SCHEMA},
    )

    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    redirect_url: Mapped[str | None] = mapped_column(String(255))  # where the frontend lands after login
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)

    permission_links: Mapped[list["RolePermission"]] = relationship(
        back_populates="role", lazy="selectin", cascade="all, delete-orphan"
    )

    @property
    def permission_keys(self) -> list[str]:
        return sorted(
            link.permission.key for link in self.permission_links if not link.permission.is_deprecated
        )


class Permission(Base):
    """Catalogue of permission keys `arki.<module>.<resource>.<action>`, synced from permissions-seed.json.
    Keys removed from the seed are marked `is_deprecated` (never deleted) and stop granting access."""

    __tablename__ = "permissions"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(150), unique=True)
    module: Mapped[str] = mapped_column(String(50))
    resource: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(50))
    description: Mapped[str | None] = mapped_column(Text)
    allowed_client_types: Mapped[list | None] = mapped_column(JSONType)  # planned; null = all clients
    is_allowed_for_owner: Mapped[bool] = mapped_column(Boolean, default=False)  # planned
    is_deprecated: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RolePermission(Base):
    __tablename__ = "role_permissions"
    __table_args__ = {"schema": SCHEMA}

    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identity.roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identity.permissions.id", ondelete="CASCADE"), primary_key=True
    )

    role: Mapped[Role] = relationship(back_populates="permission_links")
    permission: Mapped[Permission] = relationship(lazy="selectin")


class UserRole(Base):
    """Assignment of a role to a user. Only links with `is_active` and no past `expires_at` grant access."""

    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role_id"), {"schema": SCHEMA})

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identity.users.id", ondelete="CASCADE"), index=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identity.roles.id", ondelete="CASCADE"), index=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_preferred: Mapped[bool] = mapped_column(Boolean, default=False)
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship(back_populates="role_links", foreign_keys=[user_id])
    role: Mapped[Role] = relationship(lazy="selectin")


class AuthSession(Base):
    """One login on one device. Access tokens carry the session id, so revoking the session logs that
    device out immediately. Status: active | revoked | expired."""

    __tablename__ = "sessions"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identity.users.id", ondelete="CASCADE"), index=True
    )
    device: Mapped[str | None] = mapped_column(String(255))  # user agent
    ip: Mapped[str | None] = mapped_column(String(64))
    client_type: Mapped[str] = mapped_column(String(20), default="web")
    status: Mapped[str] = mapped_column(String(20), default="active")
    remember: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(50))


class RefreshToken(Base):
    """Rotating refresh tokens; only the SHA-256 hash is stored. Each use revokes the token and issues
    a new one (`replaced_by_id`)."""

    __tablename__ = "refresh_tokens"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identity.sessions.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LoginHistory(Base):
    """Every login attempt, successful or not. `reason`: success | invalid_credentials | locked | inactive."""

    __tablename__ = "login_history"
    __table_args__ = (Index("ix_login_history_user_at", "user_id", "at"), {"schema": SCHEMA})

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("identity.users.id", ondelete="SET NULL"))
    login: Mapped[str] = mapped_column(String(255))  # what was typed (email or phone)
    success: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str] = mapped_column(String(50))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    client_type: Mapped[str | None] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, server_default=func.now())


class PasswordHistory(Base):
    """Previous password hashes, used to block reusing the last PASSWORD_HISTORY passwords."""

    __tablename__ = "password_history"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identity.users.id", ondelete="CASCADE"), index=True
    )
    password_hash: Mapped[str] = mapped_column(String(255))
    # Python-side default: several rows in one transaction must still sort in insert order.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
