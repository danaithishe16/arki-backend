"""Pydantic request/response schemas for Service requests: the exact JSON the frontend sends and receives.
Contract: docs/api.md ("Service requests and field jobs"); rules: docs/requests.md."""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, StringConstraints

from app.modules.services.forms import FormSchemaDef, LocalizedText

RequestStatus = Literal["new", "scheduled", "completed", "cancelled"]
Priority = Literal["normal", "urgent"]
StaffChannel = Literal["staff", "phone"]
EventKind = Literal["created", "status", "assigned", "note", "updated"]

# --- input ---------------------------------------------------------------------------------------------


class PublicBooking(BaseModel):
    """The website booking form. `phone` is checked in the service (field `phone`, same message as
    customers). `website` is a hidden honeypot field: people leave it empty, bots fill it in."""

    service_code: str = Field(min_length=1, max_length=50)
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    phone: str = Field(min_length=1, max_length=40)
    email: EmailStr | None = None
    answers: dict[str, Any] = Field(default_factory=dict)
    language: Literal["en", "am"] = "en"
    website: str = ""


class BookingReceived(BaseModel):
    number: str
    status: str


class RequestCreate(BaseModel):
    customer_id: UUID
    site_id: UUID | None = None
    service_id: UUID
    answers: dict[str, Any] = Field(default_factory=dict)
    priority: Priority = "normal"
    channel: StaffChannel = "staff"
    requested_date: date | None = None
    notes: str | None = Field(None, max_length=5000)
    assigned_to: UUID | None = None


class RequestUpdate(BaseModel):
    """Every field optional; send only what changes. `null` clears site_id, requested_date and notes."""

    site_id: UUID | None = None
    priority: Priority | None = None
    requested_date: date | None = None
    notes: str | None = Field(None, max_length=5000)
    answers: dict[str, Any] | None = None


class StatusChange(BaseModel):
    status: RequestStatus
    note: str | None = Field(None, max_length=2000)
    scheduled_date: date | None = None


class AssignRequest(BaseModel):
    user_id: UUID | None = Field(description="Staff user to assign; null = unassign")


class NoteCreate(BaseModel):
    note: str = Field(min_length=1, max_length=2000)


# --- output --------------------------------------------------------------------------------------------


class UserRef(BaseModel):
    id: UUID
    name: str


class CustomerRef(BaseModel):
    id: UUID
    code: str
    name: str
    phone: str


class CustomerDetail(CustomerRef):
    email: str | None
    status: str


class ServiceRef(BaseModel):
    id: UUID
    code: str
    short_name: LocalizedText


class ServiceDetail(ServiceRef):
    name: LocalizedText


class SiteRef(BaseModel):
    id: UUID
    name: str
    city: str | None
    subcity: str | None
    woreda: str | None
    address_line: str | None
    landmark: str | None


class RequestListItem(BaseModel):
    id: UUID
    number: str
    status: str
    priority: str
    channel: str
    created_at: datetime
    requested_date: date | None
    scheduled_date: date | None
    customer: CustomerRef
    service: ServiceRef
    assigned: UserRef | None


class RequestOut(BaseModel):
    id: UUID
    number: str
    status: str
    priority: str
    channel: str
    created_at: datetime
    updated_at: datetime
    requested_date: date | None
    scheduled_date: date | None
    completed_at: datetime | None
    cancel_reason: str | None
    notes: str | None
    contact_name: str | None
    contact_phone: str | None
    contact_email: str | None
    answers: dict[str, Any]
    form_version: int | None
    form: FormSchemaDef | None = Field(description="The form version this request was filled with")
    customer: CustomerDetail
    site: SiteRef | None
    service: ServiceDetail
    assigned: UserRef | None
    created_by_name: str | None


class RequestCounts(BaseModel):
    new: int
    scheduled: int
    completed: int
    cancelled: int


class TimelineEvent(BaseModel):
    id: UUID
    kind: str
    from_status: str | None
    to_status: str | None
    note: str | None
    data: dict[str, Any] | None
    actor_id: UUID | None
    actor_name: str | None
    at: datetime
