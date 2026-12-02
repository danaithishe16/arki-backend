"""Shared FastAPI dependencies: database session and the current user.

`get_current_user` runs on every protected request:
1. read the access token from the `arkiAccessToken` cookie (or `Authorization: Bearer ...`);
2. verify its signature and expiry;
3. check the session in the token is still active (logout/revocation takes effect immediately);
4. check the user is still active and not deleted;
5. load the user's permission keys from their active, non-expired roles.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotAuthenticated
from app.core.security import decode_access_token
from app.core.time import as_utc, utcnow
from app.db.session import SessionLocal

ACCESS_COOKIE = "arkiAccessToken"
REFRESH_COOKIE = "arkiRefreshToken"


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


DB = Annotated[AsyncSession, Depends(get_db)]


@dataclass
class CurrentUser:
    id: UUID
    session_id: UUID
    user_type: str  # "staff" | "customer"
    permissions: set[str] = field(default_factory=set)
    roles: list[str] = field(default_factory=list)


def read_access_token(request: Request) -> str | None:
    token = request.cookies.get(ACCESS_COOKIE)
    auth = request.headers.get("Authorization", "")
    if not token and auth.startswith("Bearer "):
        token = auth.removeprefix("Bearer ").strip()
    return token or None


async def get_current_user(request: Request, db: DB) -> CurrentUser:
    # Imported here to keep app.core free of import-time dependencies on modules.
    from app.modules.identity import repository as identity_repo

    token = read_access_token(request)
    if not token:
        raise NotAuthenticated()
    try:
        claims = decode_access_token(token)
        user_id, session_id = UUID(claims["user_id"]), UUID(claims["session_id"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise NotAuthenticated("Invalid or expired access token") from exc

    session = await identity_repo.get_session(db, session_id)
    if (
        session is None
        or session.user_id != user_id
        or session.status != "active"
        or as_utc(session.expires_at) <= utcnow()
    ):
        raise NotAuthenticated("Session has ended")

    user = await identity_repo.get_user(db, user_id)
    if user is None or not user.is_active:
        raise NotAuthenticated("Account is not active")

    permissions, roles = await identity_repo.load_access(db, user_id)
    return CurrentUser(
        id=user_id, session_id=session_id, user_type=user.user_type, permissions=permissions, roles=roles
    )


Current = Annotated[CurrentUser, Depends(get_current_user)]
