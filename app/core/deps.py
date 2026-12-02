"""Shared FastAPI dependencies: database session and the current user."""
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from uuid import UUID

import jwt
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotAuthenticated
from app.core.security import decode_access_token
from app.db.session import SessionLocal

ACCESS_COOKIE = "arkiAccessToken"
REFRESH_COOKIE = "arkiRefreshToken"


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


@dataclass
class CurrentUser:
    id: UUID
    session_id: UUID
    user_type: str  # "staff" | "customer"
    permissions: set[str] = field(default_factory=set)


async def get_current_user(request: Request) -> CurrentUser:
    token = request.cookies.get(ACCESS_COOKIE)
    auth = request.headers.get("Authorization", "")
    if not token and auth.startswith("Bearer "):
        token = auth.removeprefix("Bearer ")
    if not token:
        raise NotAuthenticated()
    try:
        claims = decode_access_token(token)
    except jwt.PyJWTError as exc:
        raise NotAuthenticated() from exc
    # TODO(identity): check the session is active and load permissions (cached in Redis per session).
    return CurrentUser(
        id=UUID(claims["user_id"]),
        session_id=UUID(claims["session_id"]),
        user_type=claims.get("user_type", "staff"),
    )
