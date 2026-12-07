"""Business logic for Service requests. Routers call these; they call the repository, audit, and commit.

Rules (docs/requests.md):
- `number` (REQ-2026-00001) is given by the system, numbered per fiscal year, and never changes; so does
  `fiscal_year_id` (from the creation date).
- One `status` field with the moves in TRANSITIONS; every move writes a timeline event and an audit row.
- Answers are checked against the service's booking form; the form version is stored with the request and
  later edits are checked against that same version.
- Website bookings (no login) find the customer by phone or create a `lead`; honeypot + rate limit.
- Completed and cancelled requests cannot be edited (REQUEST_CLOSED); reopen a cancelled one first.
"""

import secrets
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.client import ClientInfo
from app.core.deps import CurrentUser
from app.core.errors import AppError, Conflict, NotFound
from app.core.fiscal import fiscal_year_bounds, get_or_create_fiscal_year, next_number
from app.core.phone import normalize_phone
from app.core.time import as_utc, today_local, utcnow
from app.modules.customers import repository as customers_repo
from app.modules.customers import service as customers_service
from app.modules.customers.models import Customer
from app.modules.customers.schemas import CustomerCreate
from app.modules.identity import repository as identity_repo
from app.modules.identity.models import User
from app.modules.requests import repository as repo
from app.modules.requests.models import RequestEvent, ServiceRequest
from app.modules.requests.schemas import (
    BookingReceived,
    CustomerDetail,
    CustomerRef,
    PublicBooking,
    RequestCounts,
    RequestCreate,
    RequestListItem,
    RequestOut,
    RequestUpdate,
    ServiceDetail,
    ServiceRef,
    SiteRef,
    StatusChange,
    TimelineEvent,
    UserRef,
)
from app.modules.services import repository as services_repo
from app.modules.services.forms import FormSchemaDef, validate_answers
from app.modules.services.models import Service

# Allowed status moves. scheduled -> scheduled is a reschedule (new date).
TRANSITIONS: dict[str, list[str]] = {
    "new": ["scheduled", "cancelled"],
    "scheduled": ["new", "scheduled", "completed", "cancelled"],
    "completed": [],
    "cancelled": ["new"],
}
STATUSES = ["new", "scheduled", "completed", "cancelled"]
CLOSED = {"completed", "cancelled"}

WEB_LIMIT = 5  # website bookings per IP ...
WEB_WINDOW_MINUTES = 10  # ... within this many minutes

REQUEST_AUDIT = ["number", "status", "priority", "requested_date", "scheduled_date", "assigned_to"]
UPDATE_NULLABLE = {
    "site_id",
    "requested_date",
    "notes",
}  # `null` clears these; for the rest it means "no change"
PHONE_MESSAGE = "Not a valid phone number (example: 0911223344 or +251911223344)"  # as in customers

# --- helpers -------------------------------------------------------------------------------------------


def _field_error(field: str, message: str) -> AppError:
    """422 VALIDATION_ERROR in the same shape as request-body errors, for checks that need the database."""
    return AppError(
        "VALIDATION_ERROR",
        message,
        422,
        {"errors": [{"field": field, "message": message, "type": "value_error"}]},
    )


def _snapshot(req: ServiceRequest) -> dict[str, Any]:
    out = {}
    for f in REQUEST_AUDIT:
        value = getattr(req, f)
        out[f] = value if value is None or isinstance(value, str) else str(value)
    return out


async def _audit(
    db: AsyncSession,
    actor: CurrentUser | None,
    client: ClientInfo | None,
    action: str,
    req: ServiceRequest,
    before: dict | None = None,
    after: dict | None = None,
) -> None:
    await record_audit(
        db,
        actor_id=actor.id if actor else None,
        action=action,
        entity="service_request",
        entity_id=req.id,
        before=before,
        after=after,
        ip=client.ip if client else None,
    )


async def _add_event(
    db: AsyncSession,
    req: ServiceRequest,
    kind: str,
    actor: CurrentUser | None,
    *,
    from_status: str | None = None,
    to_status: str | None = None,
    note: str | None = None,
    data: dict | None = None,
) -> RequestEvent:
    """Append a timeline event. `at` is kept strictly after the previous event, so the order is stable even
    when two events land within the clock's resolution."""
    at = utcnow()
    last = as_utc(await repo.last_event_at(db, req.id))
    if last is not None and at <= last:
        at = last + timedelta(microseconds=1)
    event = RequestEvent(
        request_id=req.id,
        kind=kind,
        from_status=from_status,
        to_status=to_status,
        note=note,
        data=data,
        actor_id=actor.id if actor else None,
        at=at,
    )
    db.add(event)
    await db.flush()
    return event


def _date_from_answers(answers: dict[str, Any]) -> date | None:
    value = answers.get("preferred_date")
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


async def _check_answers(
    db: AsyncSession, service_id: UUID, answers: dict[str, Any], version: int | None = None, *, current: bool
) -> tuple[dict[str, Any], int | None]:
    """Check answers against the service's current form (`current`) or form `version`.
    Returns (cleaned answers, form version or None). Raises 422 FORM_INVALID."""
    if current:
        form = await services_repo.current_form(db, service_id)
    else:
        form = await services_repo.get_form_version(db, service_id, version) if version is not None else None
    if form is None:
        if answers:
            raise AppError(
                "FORM_INVALID",
                "Some answers are not valid",
                422,
                {
                    "errors": [
                        {"field": "_form", "message": "This service has no booking form; send no answers"}
                    ]
                },
            )
        return {}, None
    return validate_answers(FormSchemaDef.model_validate(form.schema), answers), form.version


async def _get_request(db: AsyncSession, request_id: UUID) -> ServiceRequest:
    req = await repo.get_request(db, request_id)
    if req is None:
        raise NotFound("Service request")
    return req


async def _check_site(db: AsyncSession, customer_id: UUID, site_id: UUID) -> None:
    site = await customers_repo.get_site(db, site_id)
    if site is None or site.customer_id != customer_id:
        raise _field_error("site_id", "The site does not belong to this customer")


async def _check_assignee(db: AsyncSession, user_id: UUID, field: str) -> User:
    user = await identity_repo.get_user(db, user_id)
    if user is None or not user.is_active or user.user_type != "staff":
        raise _field_error(field, "Choose an active staff user")
    return user


def _name(user: User) -> str:
    return f"{user.first_name} {user.last_name}".strip()


async def _new_request(db: AsyncSession, **fields: Any) -> ServiceRequest:
    today = today_local()
    fiscal_year = await get_or_create_fiscal_year(db, today)
    number = await next_number(db, "service_request", "REQ", today)
    req = ServiceRequest(number=number, fiscal_year_id=fiscal_year.id, created_at=utcnow(), **fields)
    db.add(req)
    await db.flush()
    return req


# --- output --------------------------------------------------------------------------------------------


def _customer_ref(c: Customer) -> CustomerRef:
    return CustomerRef(id=c.id, code=c.code, name=c.name, phone=c.phone)


def _service_ref(s: Service) -> ServiceRef:
    return ServiceRef(id=s.id, code=s.code, short_name=s.short_name)


async def list_items(db: AsyncSession, rows: list[ServiceRequest]) -> list[RequestListItem]:
    customers = await repo.customers_by_id(db, (r.customer_id for r in rows))
    services = await repo.services_by_id(db, (r.service_id for r in rows))
    names = await identity_repo.user_names(db, (r.assigned_to for r in rows))
    return [
        RequestListItem(
            id=r.id,
            number=r.number,
            status=r.status,
            priority=r.priority,
            channel=r.channel,
            created_at=r.created_at,
            requested_date=r.requested_date,
            scheduled_date=r.scheduled_date,
            customer=_customer_ref(customers[r.customer_id]),
            service=_service_ref(services[r.service_id]),
            assigned=UserRef(id=r.assigned_to, name=names.get(r.assigned_to, "")) if r.assigned_to else None,
        )
        for r in rows
    ]


async def to_out(db: AsyncSession, req: ServiceRequest) -> RequestOut:
    customer = (await repo.customers_by_id(db, [req.customer_id]))[req.customer_id]
    service = (await repo.services_by_id(db, [req.service_id]))[req.service_id]
    site = await repo.get_site_any(db, req.site_id) if req.site_id else None
    form = (
        await services_repo.get_form_version(db, req.service_id, req.form_version)
        if req.form_version is not None
        else None
    )
    names = await identity_repo.user_names(db, [req.assigned_to, req.created_by])
    return RequestOut(
        id=req.id,
        number=req.number,
        status=req.status,
        priority=req.priority,
        channel=req.channel,
        created_at=req.created_at,
        updated_at=req.updated_at,
        requested_date=req.requested_date,
        scheduled_date=req.scheduled_date,
        completed_at=req.completed_at,
        cancel_reason=req.cancel_reason,
        notes=req.notes,
        contact_name=req.contact_name,
        contact_phone=req.contact_phone,
        contact_email=req.contact_email,
        answers=req.answers or {},
        form_version=req.form_version,
        form=FormSchemaDef.model_validate(form.schema) if form else None,
        customer=CustomerDetail(
            id=customer.id,
            code=customer.code,
            name=customer.name,
            phone=customer.phone,
            email=customer.email,
            status=customer.status,
        ),
        site=SiteRef.model_validate(site, from_attributes=True) if site else None,
        service=ServiceDetail(
            id=service.id, code=service.code, short_name=service.short_name, name=service.name
        ),
        assigned=UserRef(id=req.assigned_to, name=names.get(req.assigned_to, ""))
        if req.assigned_to
        else None,
        created_by_name=names.get(req.created_by) if req.created_by else None,
    )


async def _event_out(db: AsyncSession, events: list[RequestEvent]) -> list[TimelineEvent]:
    names = await identity_repo.user_names(db, (e.actor_id for e in events))
    return [
        TimelineEvent(
            id=e.id,
            kind=e.kind,
            from_status=e.from_status,
            to_status=e.to_status,
            note=e.note,
            data=e.data,
            actor_id=e.actor_id,
            actor_name=names.get(e.actor_id) if e.actor_id else None,
            at=e.at,
        )
        for e in events
    ]


# --- website booking -----------------------------------------------------------------------------------


def _fake_number() -> str:
    start, _ = fiscal_year_bounds(today_local())
    return f"REQ-{start.year}-{secrets.randbelow(90000) + 10000:05d}"


async def book_from_website(db: AsyncSession, data: PublicBooking, client: ClientInfo) -> BookingReceived:
    """Website booking (no login). Bots that fill the honeypot get a normal-looking answer but nothing is
    saved. Errors: TOO_MANY_REQUESTS 429, VALIDATION_ERROR 422 (`phone`), NOT_FOUND 404 (unknown or
    hidden service), FORM_INVALID 422."""
    if data.website.strip():
        return BookingReceived(number=_fake_number(), status="new")
    now = utcnow()
    if client.ip:
        since = now - timedelta(minutes=WEB_WINDOW_MINUTES)
        if await repo.count_recent_web(db, client.ip, since) >= WEB_LIMIT:
            raise AppError("TOO_MANY_REQUESTS", "Too many bookings. Please try again in a few minutes.", 429)
    phone = normalize_phone(data.phone)
    if phone is None:
        raise _field_error("phone", PHONE_MESSAGE)
    service = await services_repo.get_service_by_code(db, data.service_code)
    if service is None or not service.is_active:
        raise NotFound("Service")
    answers, form_version = await _check_answers(db, service.id, data.answers, current=True)

    name = data.name.strip()
    email = str(data.email).lower() if data.email else None
    customer = await customers_service.find_by_phone(db, phone)
    if customer is None:
        customer = await customers_service.create_web_lead(
            db,
            CustomerCreate(
                type="individual",
                name=name,
                phone=phone,
                email=email,
                language=data.language,
                status="lead",
                source="web",
            ),
            client,
        )
    req = await _new_request(
        db,
        customer_id=customer.id,
        service_id=service.id,
        form_version=form_version,
        answers=answers,
        status="new",
        priority="normal",
        channel="web",
        requested_date=_date_from_answers(answers),
        contact_name=name,
        contact_phone=phone,
        contact_email=email,
        ip=client.ip,
    )
    await _add_event(db, req, "created", None, to_status="new", data={"channel": "web"})
    await _audit(db, None, client, "service_request.web_create", req, after=_snapshot(req))
    await db.commit()
    return BookingReceived(number=req.number, status=req.status)


# --- staff ---------------------------------------------------------------------------------------------


async def get_request(db: AsyncSession, request_id: UUID) -> RequestOut:
    return await to_out(db, await _get_request(db, request_id))


async def counts(db: AsyncSession, assigned_to: UUID | None) -> RequestCounts:
    by_status = await repo.count_by_status(db, assigned_to)
    return RequestCounts(**{s: by_status.get(s, 0) for s in STATUSES})


async def assignees(db: AsyncSession) -> list[UserRef]:
    return [UserRef(id=u.id, name=_name(u)) for u in await repo.active_staff_users(db)]


async def create_request(
    db: AsyncSession, actor: CurrentUser, data: RequestCreate, client: ClientInfo
) -> RequestOut:
    """Errors: NOT_FOUND 404 (customer, service), SERVICE_INACTIVE 409, VALIDATION_ERROR 422 (`site_id`,
    `assigned_to`), FORM_INVALID 422. The router checks the .assign permission when `assigned_to` is sent."""
    customer = await customers_service.get_customer(db, data.customer_id)
    service = await services_repo.get_service(db, data.service_id)
    if service is None:
        raise NotFound("Service")
    if not service.is_active:
        raise Conflict("SERVICE_INACTIVE", "This service is switched off; switch it on to take requests")
    if data.site_id is not None:
        await _check_site(db, customer.id, data.site_id)
    if data.assigned_to is not None:
        await _check_assignee(db, data.assigned_to, "assigned_to")
    answers, form_version = await _check_answers(db, service.id, data.answers, current=True)
    req = await _new_request(
        db,
        customer_id=customer.id,
        site_id=data.site_id,
        service_id=service.id,
        form_version=form_version,
        answers=answers,
        status="new",
        priority=data.priority,
        channel=data.channel,
        requested_date=data.requested_date or _date_from_answers(answers),
        notes=data.notes,
        assigned_to=data.assigned_to,
        created_by=actor.id,
    )
    event_data: dict[str, Any] = {"channel": data.channel}
    if data.assigned_to:
        event_data["assigned_to"] = str(data.assigned_to)
    await _add_event(db, req, "created", actor, to_status="new", data=event_data)
    await _audit(db, actor, client, "service_request.create", req, after=_snapshot(req))
    await db.commit()
    await db.refresh(req)
    return await to_out(db, req)


async def update_request(
    db: AsyncSession, actor: CurrentUser, request_id: UUID, data: RequestUpdate, client: ClientInfo
) -> RequestOut:
    """Errors: NOT_FOUND 404, REQUEST_CLOSED 409, VALIDATION_ERROR 422 (`site_id`), FORM_INVALID 422."""
    req = await _get_request(db, request_id)
    if req.status in CLOSED:
        raise Conflict("REQUEST_CLOSED", f"A {req.status} request cannot be edited", {"status": req.status})
    sent = data.model_dump(exclude_unset=True)
    changes = {k: v for k, v in sent.items() if v is not None or k in UPDATE_NULLABLE}
    # Only a NEW site is checked: after a customer merge the request keeps the old customer while its
    # sites moved to the merge target, and re-sending the current site must not block other edits.
    if changes.get("site_id") is not None and changes["site_id"] != req.site_id:
        await _check_site(db, req.customer_id, changes["site_id"])
    if "answers" in changes:
        changes["answers"], _ = await _check_answers(
            db, req.service_id, changes["answers"], req.form_version, current=False
        )
    changed = [k for k, v in changes.items() if getattr(req, k) != v]
    if not changed:
        return await to_out(db, req)
    before = _snapshot(req)
    for key in changed:
        setattr(req, key, changes[key])
    req.updated_by = actor.id
    await _add_event(db, req, "updated", actor, data={"fields": changed})
    await _audit(
        db, actor, client, "service_request.update", req, before, {**_snapshot(req), "fields": changed}
    )
    await db.commit()
    await db.refresh(req)
    return await to_out(db, req)


async def change_status(
    db: AsyncSession, actor: CurrentUser, request_id: UUID, data: StatusChange, client: ClientInfo
) -> RequestOut:
    """Move along TRANSITIONS. Errors: NOT_FOUND 404, INVALID_STATUS_CHANGE 409 (`details.from`, `to`,
    `allowed`), VALIDATION_ERROR 422 (`scheduled_date` when scheduling, `note` when cancelling)."""
    req = await _get_request(db, request_id)
    old, new = req.status, data.status
    allowed = TRANSITIONS.get(old, [])
    if new not in allowed:
        message = (
            f"A {old} request cannot change status"
            if not allowed
            else f"A {old} request cannot move to {new}"
        )
        raise Conflict("INVALID_STATUS_CHANGE", message, {"from": old, "to": new, "allowed": allowed})
    note = data.note.strip() if data.note and data.note.strip() else None
    if new == "scheduled" and data.scheduled_date is None:
        raise _field_error("scheduled_date", "Choose the date to schedule the request")
    if new == "cancelled" and note is None:
        raise _field_error("note", "Say why the request is cancelled")

    before = _snapshot(req)
    event_data: dict[str, Any] | None = None
    if new == "scheduled":
        event_data = {"scheduled_date": data.scheduled_date.isoformat()}
        if old == "scheduled" and req.scheduled_date:
            event_data["previous_scheduled_date"] = req.scheduled_date.isoformat()
        req.scheduled_date = data.scheduled_date
    elif new == "new":
        req.scheduled_date = None  # unschedule, or reopen a cancelled request
        req.cancel_reason = None
    elif new == "completed":
        req.completed_at = utcnow()
    elif new == "cancelled":
        req.cancel_reason = note
    req.status = new
    req.updated_by = actor.id
    await _add_event(db, req, "status", actor, from_status=old, to_status=new, note=note, data=event_data)
    await _audit(db, actor, client, "service_request.status", req, before, {**_snapshot(req), "note": note})
    await db.commit()
    await db.refresh(req)
    return await to_out(db, req)


async def assign(
    db: AsyncSession, actor: CurrentUser, request_id: UUID, user_id: UUID | None, client: ClientInfo
) -> RequestOut:
    """Assign to an active staff user, or unassign with null. Errors: NOT_FOUND 404,
    VALIDATION_ERROR 422 (`user_id`)."""
    req = await _get_request(db, request_id)
    user = await _check_assignee(db, user_id, "user_id") if user_id is not None else None
    previous = req.assigned_to
    previous_names = await identity_repo.user_names(db, [previous])
    before = _snapshot(req)
    req.assigned_to = user_id
    req.updated_by = actor.id
    await _add_event(
        db,
        req,
        "assigned",
        actor,
        data={
            "user_id": str(user_id) if user_id else None,
            "name": _name(user) if user else None,
            "previous_user_id": str(previous) if previous else None,
            "previous_name": previous_names.get(previous) if previous else None,
        },
    )
    await _audit(db, actor, client, "service_request.assign", req, before, _snapshot(req))
    await db.commit()
    await db.refresh(req)
    return await to_out(db, req)


async def add_note(
    db: AsyncSession, actor: CurrentUser, request_id: UUID, note: str, client: ClientInfo
) -> TimelineEvent:
    req = await _get_request(db, request_id)
    text = note.strip()
    if not text:
        raise _field_error("note", "Write a note")
    event = await _add_event(db, req, "note", actor, note=text)
    await _audit(db, actor, client, "service_request.note", req, after={"note": text[:200]})
    await db.commit()
    return (await _event_out(db, [event]))[0]


async def timeline(db: AsyncSession, request_id: UUID) -> list[TimelineEvent]:
    await _get_request(db, request_id)
    return await _event_out(db, list(await repo.list_events(db, request_id)))
