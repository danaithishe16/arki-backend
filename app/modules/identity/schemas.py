"""Pydantic request/response schemas for Identity."""
from uuid import UUID

from pydantic import BaseModel


class LoginRequest(BaseModel):
    login: str  # email or phone
    password: str
    remember_device: bool = False


class MeResponse(BaseModel):
    id: UUID
    user_type: str
    permissions: list[str]
