"""Pydantic request/response schemas for Services: the exact JSON the frontend sends and receives.
Contract: docs/api.md ("Services"); form format: docs/services.md."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.services.forms import FormSchemaDef, LocalizedText

Category = Literal["cleaning", "water-quality", "consultancy", "facility-management", "other"]
Unit = Literal["tank", "m3", "sample", "visit", "hour", "day", "site", "item", "km"]
CODE_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"  # kebab-case: tank-cleaning

# --- services ------------------------------------------------------------------------------------------


class ServiceCreate(BaseModel):
    code: str = Field(min_length=2, max_length=50, pattern=CODE_PATTERN, description="Permanent URL id")
    category: Category
    name: LocalizedText
    short_name: LocalizedText
    summary: LocalizedText | None = None
    provides: list[LocalizedText] = Field(default_factory=list, max_length=20)
    benefits: list[LocalizedText] = Field(default_factory=list, max_length=20)
    is_recurring: bool = False
    default_interval_days: int | None = Field(None, ge=1, le=3650)
    display_order: int = Field(0, ge=0, le=1000)

    @model_validator(mode="after")
    def _interval_for_recurring(self) -> "ServiceCreate":
        if self.is_recurring and not self.default_interval_days:
            raise ValueError("default_interval_days is required when is_recurring is true")
        return self


class ServiceUpdate(BaseModel):
    """Every field optional; `code` cannot change (website links use it)."""

    category: Category | None = None
    name: LocalizedText | None = None
    short_name: LocalizedText | None = None
    summary: LocalizedText | None = None
    provides: list[LocalizedText] | None = Field(None, max_length=20)
    benefits: list[LocalizedText] | None = Field(None, max_length=20)
    is_recurring: bool | None = None
    default_interval_days: int | None = Field(None, ge=1, le=3650)
    display_order: int | None = Field(None, ge=0, le=1000)


class ServiceOut(BaseModel):
    """Staff view of a service (admin screens)."""

    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    category: str
    name: LocalizedText
    short_name: LocalizedText
    summary: LocalizedText | None
    provides: list[LocalizedText]
    benefits: list[LocalizedText]
    is_recurring: bool
    default_interval_days: int | None
    display_order: int
    is_active: bool
    form_version: int | None = None  # current booking-form version, None = no form yet
    created_at: datetime
    updated_at: datetime


# --- form schemas --------------------------------------------------------------------------------------


class FormSchemaOut(BaseModel):
    version: int
    is_current: bool
    schema_: FormSchemaDef = Field(alias="schema", serialization_alias="schema")
    created_by: UUID | None
    created_at: datetime

    model_config = ConfigDict(populate_by_name=True)


# --- prices --------------------------------------------------------------------------------------------

Money = Decimal  # sent as a string, e.g. "2500.00", always Ethiopian Birr (ETB)


class PriceItemCreate(BaseModel):
    name: LocalizedText
    unit: Unit
    unit_price: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    vat_rate: Decimal = Field(Decimal("15.00"), ge=0, le=100, max_digits=5, decimal_places=2)
    valid_from: date
    valid_to: date | None = None
    display_order: int = Field(0, ge=0, le=1000)

    @model_validator(mode="after")
    def _dates(self) -> "PriceItemCreate":
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("valid_to must be on or after valid_from")
        return self


class PriceItemUpdate(BaseModel):
    name: LocalizedText | None = None
    unit: Unit | None = None
    unit_price: Decimal | None = Field(None, ge=0, max_digits=14, decimal_places=2)
    vat_rate: Decimal | None = Field(None, ge=0, le=100, max_digits=5, decimal_places=2)
    valid_from: date | None = None
    valid_to: date | None = None
    display_order: int | None = Field(None, ge=0, le=1000)


class PriceItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    service_id: UUID
    name: LocalizedText
    unit: str
    unit_price: Money
    vat_rate: Money
    price_with_vat: Money
    valid_from: date
    valid_to: date | None
    display_order: int
    is_active: bool
    is_current: bool


class PublicPriceOut(BaseModel):
    name: LocalizedText
    unit: str
    unit_price: Money
    vat_rate: Money
    price_with_vat: Money


# --- public catalogue ----------------------------------------------------------------------------------


class PublicServiceOut(BaseModel):
    """What the website gets: only active services, the current form and today's prices. No internal ids."""

    code: str
    category: str
    name: LocalizedText
    short_name: LocalizedText
    summary: LocalizedText | None
    provides: list[LocalizedText]
    benefits: list[LocalizedText]
    is_recurring: bool
    default_interval_days: int | None
    form_version: int | None
    form: FormSchemaDef | None
    prices: list[PublicPriceOut]
