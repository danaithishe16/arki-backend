"""Cross-module tables in the `core` schema: fiscal years, audit log, document number sequences.

See docs/database.md ("core") and docs/architecture.md ("Fiscal years").
"""

import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base, EntityMixin, JSONType

SCHEMA = "core"


class FiscalYear(Base, EntityMixin):
    """Ethiopian fiscal year, 8 July – 7 July. Status: open → closed (read-only records) → archived."""

    __tablename__ = "fiscal_years"
    __table_args__ = {"schema": SCHEMA}

    name: Mapped[str] = mapped_column(String(20), unique=True)  # e.g. "FY2026/27"
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="open")


class AuditLog(Base):
    """Append-only record of every administrative change (who, what, before/after, from where)."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_entity", "entity", "entity_id"),
        Index("ix_audit_logs_at", "at"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    proxied_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(String(100))  # e.g. "user.create", "role.permissions_assign"
    entity: Mapped[str] = mapped_column(String(100))  # e.g. "user", "role"
    entity_id: Mapped[str | None] = mapped_column(String(64))
    before: Mapped[dict | None] = mapped_column(JSONType)
    after: Mapped[dict | None] = mapped_column(JSONType)
    ip: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, server_default=func.now())


class NumberSequence(Base):
    """Per-document-type, per-fiscal-year counters (REQ-2026-00001). See `app.core.fiscal.next_number`."""

    __tablename__ = "number_sequences"
    __table_args__ = (UniqueConstraint("doc_type", "fiscal_year_id"), {"schema": SCHEMA})

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    doc_type: Mapped[str] = mapped_column(String(50))
    fiscal_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.fiscal_years.id"))
    prefix: Mapped[str] = mapped_column(String(20))
    next_value: Mapped[int] = mapped_column(Integer, default=1)
