"""SQLAlchemy models for Customers (schema `customers`): customers, their contacts, sites and assets.

Column meanings: docs/database.md ("customers"); rules: docs/customers.md.
No ORM relationships on purpose: children are loaded with explicit queries (async code must never
lazy-load), and moving them during a merge is one UPDATE per table.
"""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Index, Numeric, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, EntityMixin, JSONType

SCHEMA = "customers"


class Customer(Base, EntityMixin):
    """A person or organisation Arki serves. `code` (CUS-2026-00001) is given by the system and never
    changes. Phone numbers are stored normalised (+2519...), emails lowercase, so duplicates can be found."""

    __tablename__ = "customers"
    __table_args__ = (
        Index("ix_customers_customers_phone", "phone"),
        Index("ix_customers_customers_email", "email"),
        Index("ix_customers_customers_tin", "tin"),
        {"schema": SCHEMA},
    )

    code: Mapped[str] = mapped_column(String(30), unique=True)
    type: Mapped[str] = mapped_column(String(20))  # individual | business | government | ngo
    name: Mapped[str] = mapped_column(String(200))  # person's full name or organisation name
    tin: Mapped[str | None] = mapped_column(String(20))  # Ethiopian Taxpayer Identification Number
    phone: Mapped[str] = mapped_column(String(20))  # main phone, E.164 (+251...)
    email: Mapped[str | None] = mapped_column(String(255))
    region: Mapped[str | None] = mapped_column(String(100))  # e.g. Addis Ababa, Oromia
    city: Mapped[str | None] = mapped_column(String(100))
    subcity: Mapped[str | None] = mapped_column(String(100))
    woreda: Mapped[str | None] = mapped_column(String(100))
    kebele: Mapped[str | None] = mapped_column(String(100))
    address_line: Mapped[str | None] = mapped_column(String(300))
    preferred_channel: Mapped[str] = mapped_column(String(10), default="sms")  # sms | email | phone
    language: Mapped[str] = mapped_column(String(2), default="en")  # en | am
    status: Mapped[str] = mapped_column(String(10), default="active")  # lead | active | inactive
    source: Mapped[str] = mapped_column(String(20), default="staff")  # staff | web | ai | import | referral
    account_manager_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # staff user responsible
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # portal login (identity.users), later
    notes: Mapped[str | None] = mapped_column(Text)
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # set when merged away (and deleted)


class CustomerContact(Base, EntityMixin):
    """A person to call at a business customer (e.g. facility manager). At most one is primary."""

    __tablename__ = "customer_contacts"
    __table_args__ = {"schema": SCHEMA}

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.customers.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(150))
    role: Mapped[str | None] = mapped_column(String(100))  # job title, e.g. "Facility manager"
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(255))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)


class Site(Base, EntityMixin):
    """A place where Arki works for the customer: a building, compound, school, factory. A customer can
    have many sites; jobs and assets belong to a site."""

    __tablename__ = "sites"
    __table_args__ = {"schema": SCHEMA}

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.customers.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(150))  # e.g. "Head office, Bole"
    region: Mapped[str | None] = mapped_column(String(100))
    city: Mapped[str | None] = mapped_column(String(100))
    subcity: Mapped[str | None] = mapped_column(String(100))
    woreda: Mapped[str | None] = mapped_column(String(100))
    kebele: Mapped[str | None] = mapped_column(String(100))
    address_line: Mapped[str | None] = mapped_column(String(300))
    landmark: Mapped[str | None] = mapped_column(String(200))  # how drivers find it
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Asset(Base, EntityMixin):
    """Something at a site that Arki services: a tank, well, pipeline, treatment unit. Service history
    (requests, results, certificates) is kept per asset from step 6 on."""

    __tablename__ = "assets"
    __table_args__ = {"schema": SCHEMA}

    site_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.sites.id", ondelete="CASCADE"), index=True
    )
    asset_type: Mapped[str] = mapped_column(String(30))  # see schemas.AssetType
    name: Mapped[str] = mapped_column(String(150))  # e.g. "Roof tank 2"
    capacity_m3: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    material: Mapped[str | None] = mapped_column(String(50))  # plastic, concrete, steel, ...
    installed_on: Mapped[date | None] = mapped_column(Date)
    attributes: Mapped[dict] = mapped_column(JSONType, default=dict)  # extra facts, e.g. {"depth_m": 120}
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
