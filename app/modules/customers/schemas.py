"""Pydantic request/response schemas for Customers: the exact JSON the frontend sends and receives.
Contract: docs/api.md ("Customers"); rules: docs/customers.md."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.phone import normalize_phone

CustomerType = Literal["individual", "business", "government", "ngo"]
CustomerStatus = Literal["lead", "active", "inactive"]
CustomerSource = Literal["staff", "web", "ai", "import", "referral"]
Channel = Literal["sms", "email", "phone"]
Language = Literal["en", "am"]
AssetType = Literal[
    "overhead_tank",
    "underground_tank",
    "reservoir",
    "water_well",
    "borehole",
    "pipeline",
    "treatment_unit",
    "other",
]
TIN_PATTERN = r"^[0-9]{10}$"  # Ethiopian TIN: 10 digits


def _phone(value: str) -> str:
    normalized = normalize_phone(value)
    if normalized is None:
        raise ValueError("Not a valid phone number (example: 0911223344 or +251911223344)")
    return normalized


def _lower(value: str) -> str:
    return value.lower()


Phone = Annotated[str, Field(max_length=25), AfterValidator(_phone)]
Email = Annotated[EmailStr, AfterValidator(_lower)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Place = Annotated[str | None, Field(max_length=100)]

# --- customers -----------------------------------------------------------------------------------------


class CustomerCreate(BaseModel):
    type: CustomerType
    name: Name
    tin: str | None = Field(None, pattern=TIN_PATTERN)
    phone: Phone
    email: Email | None = None
    region: Place = None
    city: Place = None
    subcity: Place = None
    woreda: Place = None
    kebele: Place = None
    address_line: str | None = Field(None, max_length=300)
    preferred_channel: Channel = "sms"
    language: Language = "en"
    status: CustomerStatus = "active"
    source: CustomerSource = "staff"
    account_manager_id: UUID | None = None
    notes: str | None = Field(None, max_length=5000)
    allow_duplicate: bool = Field(
        False, description="Create even when the phone, email or TIN already belongs to another customer"
    )

    @model_validator(mode="after")
    def _email_for_email_channel(self) -> "CustomerCreate":
        if self.preferred_channel == "email" and not self.email:
            raise ValueError("email is required when preferred_channel is email")
        return self


class CustomerUpdate(BaseModel):
    """Every field optional; send only what changes. `code` and `source` never change."""

    type: CustomerType | None = None
    name: Name | None = None
    tin: str | None = Field(None, pattern=TIN_PATTERN)
    phone: Phone | None = None
    email: Email | None = None
    region: Place = None
    city: Place = None
    subcity: Place = None
    woreda: Place = None
    kebele: Place = None
    address_line: str | None = Field(None, max_length=300)
    preferred_channel: Channel | None = None
    language: Language | None = None
    status: CustomerStatus | None = None
    account_manager_id: UUID | None = None
    notes: str | None = Field(None, max_length=5000)


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    type: str
    name: str
    tin: str | None
    phone: str
    email: str | None
    region: str | None
    city: str | None
    subcity: str | None
    woreda: str | None
    kebele: str | None
    address_line: str | None
    preferred_channel: str
    language: str
    status: str
    source: str
    account_manager_id: UUID | None
    user_id: UUID | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class CustomerSummary(BaseModel):
    """Short form used in lists of possible duplicates."""

    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    type: str
    name: str
    phone: str
    email: str | None
    tin: str | None
    status: str


# --- duplicates and merge ------------------------------------------------------------------------------

MatchOn = Literal["phone", "email", "tin", "name"]


class DuplicateCheck(BaseModel):
    """Ask "does this customer already exist?" before creating one. Send whatever is known."""

    name: str | None = Field(None, max_length=200)
    phone: Phone | None = None
    email: Email | None = None
    tin: str | None = Field(None, pattern=TIN_PATTERN)


class DuplicateMatch(BaseModel):
    customer: CustomerSummary
    reasons: list[MatchOn]


class DuplicateGroup(BaseModel):
    """Customers that share a phone, email or TIN: candidates for merging."""

    match_on: Literal["phone", "email", "tin"]
    value: str
    customers: list[CustomerSummary]


class MergeRequest(BaseModel):
    source_id: UUID = Field(description="The duplicate; it is removed after the merge")
    target_id: UUID = Field(description="The customer that is kept")


class MergeResult(BaseModel):
    target: CustomerOut
    moved_contacts: int
    moved_sites: int


# --- contacts ------------------------------------------------------------------------------------------


class ContactCreate(BaseModel):
    name: ShortName
    role: str | None = Field(None, max_length=100)
    phone: Phone | None = None
    email: Email | None = None
    is_primary: bool = False

    @model_validator(mode="after")
    def _reachable(self) -> "ContactCreate":
        if not self.phone and not self.email:
            raise ValueError("phone or email is required")
        return self


class ContactUpdate(BaseModel):
    name: ShortName | None = None
    role: str | None = Field(None, max_length=100)
    phone: Phone | None = None
    email: Email | None = None
    is_primary: bool | None = None


class ContactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    customer_id: UUID
    name: str
    role: str | None
    phone: str | None
    email: str | None
    is_primary: bool


# --- sites ---------------------------------------------------------------------------------------------


class SiteFields(BaseModel):
    region: Place = None
    city: Place = None
    subcity: Place = None
    woreda: Place = None
    kebele: Place = None
    address_line: str | None = Field(None, max_length=300)
    landmark: str | None = Field(None, max_length=200)
    latitude: Decimal | None = Field(None, ge=-90, le=90, max_digits=9, decimal_places=6)
    longitude: Decimal | None = Field(None, ge=-180, le=180, max_digits=9, decimal_places=6)

    @model_validator(mode="after")
    def _both_coordinates(self) -> Any:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Send both latitude and longitude, or neither")
        return self


class SiteCreate(SiteFields):
    name: ShortName


class SiteUpdate(SiteFields):
    name: ShortName | None = None
    is_active: bool | None = None


class SiteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    customer_id: UUID
    name: str
    region: str | None
    city: str | None
    subcity: str | None
    woreda: str | None
    kebele: str | None
    address_line: str | None
    landmark: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    is_active: bool


# --- assets --------------------------------------------------------------------------------------------


class AssetCreate(BaseModel):
    asset_type: AssetType
    name: ShortName
    capacity_m3: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    material: str | None = Field(None, max_length=50)
    installed_on: date | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class AssetUpdate(BaseModel):
    asset_type: AssetType | None = None
    name: ShortName | None = None
    capacity_m3: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    material: str | None = Field(None, max_length=50)
    installed_on: date | None = None
    attributes: dict[str, Any] | None = None
    is_active: bool | None = None


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    site_id: UUID
    asset_type: str
    name: str
    capacity_m3: Decimal | None
    material: str | None
    installed_on: date | None
    attributes: dict[str, Any]
    is_active: bool


# --- import --------------------------------------------------------------------------------------------


class ImportRowError(BaseModel):
    row: int = Field(description="Line number in the file (the header is line 1)")
    message: str


class ImportResult(BaseModel):
    dry_run: bool
    created: int
    skipped_duplicates: int
    errors: list[ImportRowError]
