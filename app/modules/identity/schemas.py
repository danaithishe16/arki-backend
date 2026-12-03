"""Pydantic request/response schemas for Identity. Field rules are listed in docs/api.md."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.modules.identity.models import User

PHONE_PATTERN = r"^\+?[0-9]{9,15}$"
UserType = Literal["staff", "customer"]
Language = Literal["en", "am"]

# --- auth ----------------------------------------------------------------------------------------------


class LoginRequest(BaseModel):
    login: str = Field(min_length=3, max_length=255, description="Email or phone number")
    password: str = Field(min_length=1, max_length=128)
    remember_device: bool = False


class RoleRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    redirect_url: str | None = None


class UserOut(BaseModel):
    id: UUID
    first_name: str
    last_name: str
    email: str | None
    phone: str | None
    user_type: str
    language: str
    avatar_url: str | None
    is_active: bool
    roles: list[RoleRef]
    must_change_password: bool
    last_login_at: datetime | None
    created_at: datetime | None


class MeResponse(UserOut):
    permissions: list[str]


class LoginResponse(BaseModel):
    result: Literal["success"] = "success"
    password_change_required: bool
    access_token_expires_in: int = Field(description="Seconds until the access cookie expires")
    user: MeResponse


class RefreshResponse(BaseModel):
    result: Literal["success"] = "success"
    access_token_expires_in: int


# --- me ------------------------------------------------------------------------------------------------


class ProfileUpdate(BaseModel):
    first_name: str | None = Field(None, min_length=1, max_length=100)
    last_name: str | None = Field(None, min_length=1, max_length=100)
    language: Language | None = None
    avatar_url: str | None = Field(None, max_length=500)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    device: str | None
    ip: str | None
    client_type: str
    remember: bool
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    is_current: bool = False


class RevokeSessionRequest(BaseModel):
    session_id: UUID


class LoginHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    at: datetime
    success: bool
    reason: str
    ip: str | None
    user_agent: str | None
    client_type: str | None


# --- users (admin) -------------------------------------------------------------------------------------


class UserCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: EmailStr | None = None
    phone: str | None = Field(None, pattern=PHONE_PATTERN)
    user_type: UserType = "staff"
    language: Language = "en"
    password: str = Field(min_length=1, max_length=128, description="Temporary; user must change it at login")
    role_ids: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def _email_or_phone(self) -> "UserCreate":
        if not self.email and not self.phone:
            raise ValueError("Email or phone is required")
        return self


class UserUpdate(BaseModel):
    first_name: str | None = Field(None, min_length=1, max_length=100)
    last_name: str | None = Field(None, min_length=1, max_length=100)
    email: EmailStr | None = None
    phone: str | None = Field(None, pattern=PHONE_PATTERN)
    language: Language | None = None
    avatar_url: str | None = Field(None, max_length=500)


class SetRolesRequest(BaseModel):
    role_ids: list[UUID]


class AdminPasswordReset(BaseModel):
    new_password: str = Field(min_length=1, max_length=128)


# --- roles & permissions -------------------------------------------------------------------------------


class RoleCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    description: str | None = Field(None, max_length=1000)
    redirect_url: str | None = Field(None, max_length=255)
    permission_keys: list[str] = Field(default_factory=list)


class RoleUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=100)
    description: str | None = Field(None, max_length=1000)
    redirect_url: str | None = Field(None, max_length=255)


class RoleOut(BaseModel):
    id: UUID
    name: str
    description: str | None
    redirect_url: str | None
    is_system: bool
    is_default: bool
    permission_keys: list[str]
    user_count: int
    created_at: datetime | None


class PermissionKeysRequest(BaseModel):
    keys: list[str] = Field(min_length=1)


class UserIdsRequest(BaseModel):
    user_ids: list[UUID] = Field(min_length=1)


class PermissionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    key: str
    module: str
    resource: str
    action: str
    description: str | None
    is_deprecated: bool


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    actor_id: UUID | None
    action: str
    entity: str
    entity_id: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    ip: str | None
    at: datetime
    actor_name: str | None = None  # "First Last" of the actor; null for system actions or unknown users


class AuditLogFilters(BaseModel):
    """Values for the audit-log filter drop-downs."""

    entities: list[str]
    actions: list[str]


# --- mappers -------------------------------------------------------------------------------------------


def to_user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        first_name=user.first_name,
        last_name=user.last_name,
        email=user.email,
        phone=user.phone,
        user_type=user.user_type,
        language=user.language,
        avatar_url=user.avatar_url,
        is_active=user.is_active,
        roles=[RoleRef.model_validate(role) for role in user.active_roles],
        must_change_password=bool(user.auth and user.auth.must_change_password),
        last_login_at=user.auth.last_login_at if user.auth else None,
        created_at=user.created_at,
    )


def to_me(user: User, permissions: set[str]) -> MeResponse:
    return MeResponse(**to_user_out(user).model_dump(), permissions=sorted(permissions))
