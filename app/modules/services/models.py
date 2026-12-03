"""SQLAlchemy models for Services (schema `services`): the service catalogue, versioned booking-form
schemas, and price items.

Column meanings: docs/database.md ("services"); behaviour and the form format: docs/services.md.
Text shown to customers is stored as localized JSON: {"en": "...", "am": "..."} ("am" optional).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base, EntityMixin, JSONType

SCHEMA = "services"


class Service(Base, EntityMixin):
    """One service Arki sells, e.g. tank cleaning. `code` is the permanent, URL-safe id used by the website
    (`/services/tank-cleaning`) and never changes. Services are switched off with `is_active`, never deleted,
    because requests and invoices point at them."""

    __tablename__ = "services"
    __table_args__ = {"schema": SCHEMA}

    code: Mapped[str] = mapped_column(String(50), unique=True)
    category: Mapped[str] = mapped_column(String(30))  # see schemas.Category
    name: Mapped[dict] = mapped_column(JSONType)  # {"en", "am"}: full title
    short_name: Mapped[dict] = mapped_column(JSONType)  # {"en", "am"}: menu / card title
    summary: Mapped[dict | None] = mapped_column(JSONType)  # {"en", "am"}: one-paragraph description
    provides: Mapped[list] = mapped_column(JSONType, default=list)  # [{"en", "am"}]: "What we provide"
    benefits: Mapped[list] = mapped_column(JSONType, default=list)  # [{"en", "am"}]: "Key benefits"
    is_recurring: Mapped[bool] = mapped_column(Boolean, default=False)  # e.g. cleaning every 6 months
    default_interval_days: Mapped[int | None] = mapped_column(Integer)  # used for reminders (later step)
    display_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ServiceFormSchema(Base):
    """The booking form for a service, as JSON (format in docs/services.md). Saving a form never edits the
    old one: it adds version n+1 and marks it current. Requests store the version they were filled with,
    so old answers can always be read with the form they were made for."""

    __tablename__ = "service_form_schemas"
    __table_args__ = (
        UniqueConstraint("service_id", "version"),
        # At most one current version per service.
        Index(
            "uq_service_form_schemas_current",
            "service_id",
            unique=True,
            postgresql_where=text("is_current"),
            sqlite_where=text("is_current"),
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.services.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    schema: Mapped[dict] = mapped_column(JSONType)  # {"fields": [...]}
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class PriceItem(Base, EntityMixin):
    """A price line for a service, e.g. "Overhead tank up to 5 m³ — 2,500.00 ETB per tank + 15% VAT".
    A price is *current* when active and today is between `valid_from` and `valid_to` (empty = no end).
    Money is stored as NUMERIC(14,2) in Ethiopian Birr and sent to the frontend as a decimal string."""

    __tablename__ = "price_items"
    __table_args__ = {"schema": SCHEMA}

    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.services.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[dict] = mapped_column(JSONType)  # {"en", "am"}
    unit: Mapped[str] = mapped_column(String(30))  # tank | m3 | sample | visit | hour | day | site | item
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("15.00"))  # percent
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    display_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
