"""SQLAlchemy models for CMS (schema `cms`): website sections, their published versions, the media library
and contact-form messages.

Column meanings: docs/database.md ("cms"); rules: docs/cms.md.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, EntityMixin, JSONType

SCHEMA = "cms"


class SiteSection(Base, EntityMixin):
    """One block of the public website (hero, about, contact, ...). Staff edit `draft`; publishing copies it
    to `published`, which is what the website shows. `version` counts publishes (0 = never published)."""

    __tablename__ = "site_sections"
    __table_args__ = {"schema": SCHEMA}

    key: Mapped[str] = mapped_column(String(40), unique=True)  # see content.SECTION_SCHEMAS
    draft: Mapped[dict] = mapped_column(JSONType)
    published: Mapped[dict | None] = mapped_column(JSONType)
    version: Mapped[int] = mapped_column(Integer, default=0)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class SectionVersion(Base):
    """A copy of a section's content as it was published. Append-only; used for history and restore."""

    __tablename__ = "section_versions"
    __table_args__ = (UniqueConstraint("section_key", "version"), {"schema": SCHEMA})

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    section_key: Mapped[str] = mapped_column(String(40))
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict] = mapped_column(JSONType)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class Media(Base, EntityMixin):
    """An uploaded website image. The file is `<media_dir>/<file_name>`, served at `/media/<file_name>`."""

    __tablename__ = "media"
    __table_args__ = {"schema": SCHEMA}

    file_name: Mapped[str] = mapped_column(String(100), unique=True)  # uuid hex + extension
    original_name: Mapped[str] = mapped_column(String(255))  # name on the uploader's computer
    content_type: Mapped[str] = mapped_column(String(50))  # image/png | image/jpeg | image/webp
    size: Mapped[int] = mapped_column(Integer)  # bytes
    alt: Mapped[str | None] = mapped_column(String(300))  # alternative text for screen readers


class FormSubmission(Base, EntityMixin):
    """A message sent with the website contact form (`POST /public/contact`)."""

    __tablename__ = "form_submissions"
    __table_args__ = (
        Index("ix_cms_form_submissions_status", "status"),
        Index("ix_cms_form_submissions_ip_created_at", "ip", "created_at"),
        {"schema": SCHEMA},
    )

    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(40))
    subject: Mapped[str | None] = mapped_column(String(300))
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="new")  # new | read | archived
    ip: Mapped[str | None] = mapped_column(String(64))  # sender's IP, for the rate limit
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
