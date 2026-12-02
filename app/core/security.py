"""Password hashing (Argon2id), password policy, JWT and opaque-token helpers.

Policy values mirror the HST identity-service. See docs/identity.md for how they are applied.
"""

import asyncio
import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import settings

_hasher = PasswordHasher()

MAX_FAILED_LOGINS = 5  # wrong passwords in a row before the account locks
LOCKOUT_MINUTES = 15  # how long the lock lasts
PASSWORD_HISTORY = 5  # a new password may not match any of the last N
PASSWORD_MAX_AGE_DAYS = 90  # older passwords trigger `password_change_required` at login
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


async def hash_password_async(password: str) -> str:
    """Argon2 is deliberately slow; run it off the event loop."""
    return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password: str, password_hash: str) -> bool:
    return await asyncio.to_thread(verify_password, password, password_hash)


def password_policy_errors(password: str, *, email: str | None = None, phone: str | None = None) -> list[str]:
    """Return the policy rules the password breaks (empty list = acceptable)."""
    errors: list[str] = []
    if len(password) < PASSWORD_MIN_LENGTH:
        errors.append(f"Must be at least {PASSWORD_MIN_LENGTH} characters")
    if len(password) > PASSWORD_MAX_LENGTH:
        errors.append(f"Must be at most {PASSWORD_MAX_LENGTH} characters")
    if not re.search(r"[A-Za-z]", password):
        errors.append("Must contain a letter")
    if not re.search(r"\d", password):
        errors.append("Must contain a digit")
    lowered = password.lower()
    if (email and lowered == email.lower()) or (phone and password == phone):
        errors.append("Must not be your email or phone number")
    return errors


def create_access_token(user_id: UUID, session_id: UUID, extra: dict | None = None) -> str:
    now = datetime.now(UTC)
    payload = {
        "user_id": str(user_id),
        "session_id": str(session_id),
        "jti": str(uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
        **(extra or {}),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_opaque_token() -> tuple[str, str]:
    """Return (token, sha256 hash). Store only the hash (refresh tokens, OTP links)."""
    token = secrets.token_urlsafe(48)
    return token, hash_token(token)
