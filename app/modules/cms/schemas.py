"""Pydantic request/response schemas for CMS: the exact JSON the frontend sends and receives.
Contract: docs/api.md ("CMS and public website"); rules: docs/cms.md. Section content: content.py."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

MessageStatus = Literal["new", "read", "archived"]

# --- public --------------------------------------------------------------------------------------------


class ContactMessage(BaseModel):
    """Same fields the website form posts: name, email, phone, subject, message. `website` is a hidden
    honeypot field: people leave it empty, bots fill it in."""

    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    phone: str = Field("", max_length=40)
    subject: str = Field("", max_length=300)
    message: str = Field(min_length=1, max_length=5000)
    website: str = ""


class SiteContentOut(BaseModel):
    """Section key -> content, e.g. {"hero": {...}, "about": {...}}."""

    sections: dict[str, dict[str, Any]]


# --- sections ------------------------------------------------------------------------------------------


class SectionSave(BaseModel):
    """The whole draft of one section; checked against that section's schema (content.py)."""

    content: dict[str, Any]


class SectionOut(BaseModel):
    key: str
    draft: dict[str, Any]
    published: dict[str, Any] | None
    version: int = Field(description="Number of publishes; 0 = never published")
    has_draft_changes: bool = Field(description="The draft differs from what the website shows")
    published_at: datetime | None
    published_by_name: str | None
    updated_at: datetime
    updated_by_name: str | None


class SectionVersionOut(BaseModel):
    version: int
    content: dict[str, Any]
    published_at: datetime
    published_by_name: str | None


# --- media ---------------------------------------------------------------------------------------------


class MediaOut(BaseModel):
    id: UUID
    url: str = Field(description='Site path, e.g. "/media/3f2a....png"; use it in section content')
    original_name: str
    content_type: str
    size: int
    alt: str | None
    created_at: datetime


class MediaUpdate(BaseModel):
    alt: str | None = Field(None, max_length=300)


# --- contact messages ----------------------------------------------------------------------------------


class MessageOut(BaseModel):
    id: UUID
    name: str
    email: str
    phone: str | None
    subject: str | None
    message: str
    status: str
    created_at: datetime
    read_at: datetime | None
    read_by_name: str | None


class MessageUpdate(BaseModel):
    status: MessageStatus


class MessageCounts(BaseModel):
    new: int
    read: int
    archived: int
