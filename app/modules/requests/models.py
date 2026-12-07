"""SQLAlchemy models for Service requests (schema `requests`): the request itself and its timeline.

Column meanings: docs/database.md ("requests"); rules and the status table: docs/requests.md.
No ORM relationships on purpose (async code must never lazy-load): related rows are loaded with explicit
queries in the repository.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base, EntityMixin, JSONType

SCHEMA = "requests"


class ServiceRequest(Base, EntityMixin):
    """A customer asking for a service. `number` (REQ-2026-00001) is given by the system and never changes.
    One `status` field: new, scheduled, completed, cancelled (no workflow engine; CLAUDE.md rule 2).
    `answers` were checked against the service's booking form version `form_version` (null = no form)."""

    __tablename__ = "service_requests"
    __table_args__ = (
        Index("ix_requests_service_requests_status", "status"),
        Index("ix_requests_service_requests_customer_id", "customer_id"),
        Index("ix_requests_service_requests_service_id", "service_id"),
        Index("ix_requests_service_requests_assigned_to", "assigned_to"),
        Index("ix_requests_service_requests_created_at", "created_at"),
        Index("ix_requests_service_requests_ip_created_at", "ip", "created_at"),
        {"schema": SCHEMA},
    )

    number: Mapped[str] = mapped_column(String(30), unique=True)
    fiscal_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.fiscal_years.id"))
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.customers.id"))
    site_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.sites.id"))
    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.services.id"))
    form_version: Mapped[int | None] = mapped_column(Integer)  # null = the service had no booking form
    answers: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="new")  # new | scheduled | completed | cancelled
    priority: Mapped[str] = mapped_column(String(10), default="normal")  # normal | urgent
    channel: Mapped[str] = mapped_column(String(10))  # web | staff | phone
    requested_date: Mapped[date | None] = mapped_column(Date)  # the customer's preferred date
    scheduled_date: Mapped[date | None] = mapped_column(Date)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("identity.users.id", ondelete="SET NULL")
    )
    contact_name: Mapped[str | None] = mapped_column(String(200))  # as typed in a web booking
    contact_phone: Mapped[str | None] = mapped_column(String(40))
    contact_email: Mapped[str | None] = mapped_column(String(254))
    notes: Mapped[str | None] = mapped_column(Text)  # internal staff notes
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(45))  # website bookings, for the rate limit


class RequestEvent(Base):
    """One line of a request's timeline: created, status change, assignment, note, edit.
    Append-only: never edited or deleted."""

    __tablename__ = "request_events"
    __table_args__ = (
        Index("ix_requests_request_events_request_id_at", "request_id", "at"),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("requests.service_requests.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(20))  # created | status | assigned | note | updated
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSONType)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("identity.users.id", ondelete="SET NULL")
    )  # null for website bookings
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, server_default=func.now())
