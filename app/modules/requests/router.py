"""HTTP routes for Service requests. Contract: docs/api.md ("Service requests and field jobs");
rules: docs/requests.md.

Permissions: arki.requests.service-request.read / create / update / assign. The public booking route needs
no login. Fixed paths (/counts, /assignees) are declared before /{request_id} so they match first.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi import status as http_status

from app.core.client import client_info
from app.core.deps import DB, CurrentUser
from app.core.errors import AppError, PermissionDenied
from app.core.pagination import Page, PageParams, page_params
from app.core.permissions import require_permission
from app.modules.requests import repository as repo
from app.modules.requests import service
from app.modules.requests.schemas import (
    AssignRequest,
    BookingReceived,
    NoteCreate,
    PublicBooking,
    RequestCounts,
    RequestCreate,
    RequestListItem,
    RequestOut,
    RequestStatus,
    RequestUpdate,
    StatusChange,
    TimelineEvent,
    UserRef,
)

router = APIRouter(tags=["Service requests"])

READ = "arki.requests.service-request.read"
CREATE = "arki.requests.service-request.create"
UPDATE = "arki.requests.service-request.update"
ASSIGN = "arki.requests.service-request.assign"

# --- public --------------------------------------------------------------------------------------------


@router.post(
    "/public/service-requests", response_model=BookingReceived, status_code=http_status.HTTP_202_ACCEPTED
)
async def book_service(body: PublicBooking, db: DB, request: Request) -> BookingReceived:
    """Website booking: finds the customer by phone or creates a lead, then stores the request.
    Errors: TOO_MANY_REQUESTS 429 (5 per IP per 10 minutes), NOT_FOUND 404 (unknown or hidden service),
    VALIDATION_ERROR 422 (`phone`), FORM_INVALID 422 (`details.errors[] = {field, message}`).

    TODO(notifications): raise the `request.created` notification event.
    """
    return await service.book_from_website(db, body, client_info(request))


# --- staff ---------------------------------------------------------------------------------------------

requests = APIRouter(prefix="/service-requests", tags=["Service requests"])


def _assigned_filter(value: str | None) -> UUID | str | None:
    if value is None or value == "":
        return None
    if value.lower() == repo.UNASSIGNED:
        return repo.UNASSIGNED
    try:
        return UUID(value)
    except ValueError as exc:
        message = "Send a user id or none"
        raise AppError(
            "VALIDATION_ERROR",
            message,
            422,
            {"errors": [{"field": "assigned_to", "message": message, "type": "value_error"}]},
        ) from exc


@requests.get("", response_model=Page[RequestListItem])
async def list_requests(
    db: DB,
    user: CurrentUser = Depends(require_permission(READ)),
    paging: PageParams = Depends(page_params),
    q: str | None = Query(None, description="Search number, customer name or code, phone"),
    status: RequestStatus | None = None,
    service_id: UUID | None = None,
    customer_id: UUID | None = None,
    assigned_to: str | None = Query(None, description="A user id, or `none` for unassigned requests"),
    mine: bool = Query(False, description="Only requests assigned to me"),
    fiscal_year_id: UUID | None = None,
) -> Page:
    """Newest first."""
    rows, total = await repo.list_requests(
        db,
        q=q,
        status=status,
        service_id=service_id,
        customer_id=customer_id,
        assigned_to=user.id if mine else _assigned_filter(assigned_to),
        fiscal_year_id=fiscal_year_id,
        offset=paging.offset,
        limit=paging.page_size,
    )
    return Page(
        items=await service.list_items(db, list(rows)),
        total=total,
        page=paging.page,
        page_size=paging.page_size,
    )


@requests.get("/counts", response_model=RequestCounts)
async def request_counts(
    db: DB, user: CurrentUser = Depends(require_permission(READ)), mine: bool = False
) -> RequestCounts:
    """Number of requests per status, for the list tabs."""
    return await service.counts(db, user.id if mine else None)


@requests.get("/assignees", response_model=list[UserRef])
async def assignees(db: DB, _: CurrentUser = Depends(require_permission(ASSIGN))) -> list[UserRef]:
    """Active staff users, by name: the "Assign to" picker."""
    return await service.assignees(db)


@requests.post("", response_model=RequestOut, status_code=http_status.HTTP_201_CREATED)
async def create_request(
    body: RequestCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(CREATE)),
) -> RequestOut:
    """Errors: NOT_FOUND 404, SERVICE_INACTIVE 409, VALIDATION_ERROR 422 (`site_id`, `assigned_to`),
    FORM_INVALID 422. Sending `assigned_to` also needs arki.requests.service-request.assign."""
    if body.assigned_to is not None and ASSIGN not in actor.permissions:
        raise PermissionDenied(ASSIGN)
    return await service.create_request(db, actor, body, client_info(request))


@requests.get("/{request_id}", response_model=RequestOut)
async def get_request(
    request_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> RequestOut:
    return await service.get_request(db, request_id)


@requests.put("/{request_id}", response_model=RequestOut)
async def update_request(
    request_id: UUID,
    body: RequestUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> RequestOut:
    """Send only what changes.
    Errors: REQUEST_CLOSED 409, VALIDATION_ERROR 422 (`site_id`), FORM_INVALID 422."""
    return await service.update_request(db, actor, request_id, body, client_info(request))


@requests.post("/{request_id}/status", response_model=RequestOut)
async def change_status(
    request_id: UUID,
    body: StatusChange,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> RequestOut:
    """Errors: INVALID_STATUS_CHANGE 409 (`details.from`, `to`, `allowed`), VALIDATION_ERROR 422
    (`scheduled_date` when scheduling, `note` when cancelling)."""
    return await service.change_status(db, actor, request_id, body, client_info(request))


@requests.post("/{request_id}/assign", response_model=RequestOut)
async def assign_request(
    request_id: UUID,
    body: AssignRequest,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(ASSIGN)),
) -> RequestOut:
    """`user_id: null` unassigns. Error: VALIDATION_ERROR 422 (`user_id`) unless an active staff user."""
    return await service.assign(db, actor, request_id, body.user_id, client_info(request))


@requests.post("/{request_id}/notes", response_model=TimelineEvent, status_code=http_status.HTTP_201_CREATED)
async def add_note(
    request_id: UUID,
    body: NoteCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> TimelineEvent:
    return await service.add_note(db, actor, request_id, body.note, client_info(request))


@requests.get("/{request_id}/timeline", response_model=list[TimelineEvent])
async def timeline(
    request_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> list[TimelineEvent]:
    """Oldest first."""
    return await service.timeline(db, request_id)


router.include_router(requests)
