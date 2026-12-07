"""Database access for Service requests. Only this layer builds SQLAlchemy queries; nothing here commits."""

from collections.abc import Iterable, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.customers.models import Customer, Site
from app.modules.identity.models import User
from app.modules.requests.models import RequestEvent, ServiceRequest
from app.modules.services.models import Service

UNASSIGNED = "none"  # `assigned_to=none` in the list filter

# --- requests ------------------------------------------------------------------------------------------


async def get_request(db: AsyncSession, request_id: UUID) -> ServiceRequest | None:
    return await db.scalar(
        select(ServiceRequest).where(ServiceRequest.id == request_id, ServiceRequest.deleted_at.is_(None))
    )


async def list_requests(
    db: AsyncSession,
    *,
    q: str | None = None,
    status: str | None = None,
    service_id: UUID | None = None,
    customer_id: UUID | None = None,
    assigned_to: UUID | str | None = None,
    fiscal_year_id: UUID | None = None,
    offset: int = 0,
    limit: int | None = None,
) -> tuple[Sequence[ServiceRequest], int]:
    """Newest first. `assigned_to` is a user id or UNASSIGNED."""
    stmt = select(ServiceRequest).where(ServiceRequest.deleted_at.is_(None))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.join(Customer, Customer.id == ServiceRequest.customer_id).where(
            or_(
                ServiceRequest.number.ilike(like),
                ServiceRequest.contact_phone.ilike(like),
                Customer.name.ilike(like),
                Customer.code.ilike(like),
                Customer.phone.ilike(like),
            )
        )
    if status:
        stmt = stmt.where(ServiceRequest.status == status)
    if service_id is not None:
        stmt = stmt.where(ServiceRequest.service_id == service_id)
    if customer_id is not None:
        stmt = stmt.where(ServiceRequest.customer_id == customer_id)
    if assigned_to == UNASSIGNED:
        stmt = stmt.where(ServiceRequest.assigned_to.is_(None))
    elif assigned_to is not None:
        stmt = stmt.where(ServiceRequest.assigned_to == assigned_to)
    if fiscal_year_id is not None:
        stmt = stmt.where(ServiceRequest.fiscal_year_id == fiscal_year_id)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    stmt = stmt.order_by(ServiceRequest.created_at.desc(), ServiceRequest.number.desc()).offset(offset)
    if limit is not None:
        stmt = stmt.limit(limit)
    return (await db.scalars(stmt)).all(), total


async def count_by_status(db: AsyncSession, assigned_to: UUID | None = None) -> dict[str, int]:
    stmt = (
        select(ServiceRequest.status, func.count())
        .where(ServiceRequest.deleted_at.is_(None))
        .group_by(ServiceRequest.status)
    )
    if assigned_to is not None:
        stmt = stmt.where(ServiceRequest.assigned_to == assigned_to)
    rows = await db.execute(stmt)
    return {status: count for status, count in rows.all()}


async def count_recent_web(db: AsyncSession, ip: str, since: datetime) -> int:
    """Website bookings from `ip` since `since` (for the booking rate limit)."""
    stmt = select(func.count()).where(
        ServiceRequest.channel == "web", ServiceRequest.ip == ip, ServiceRequest.created_at >= since
    )
    return await db.scalar(stmt) or 0


# --- related records (loaded in one query each, never lazily) ------------------------------------------


def _ids(values: Iterable[UUID | None]) -> set[UUID]:
    return {v for v in values if v is not None}


async def customers_by_id(db: AsyncSession, ids: Iterable[UUID | None]) -> dict[UUID, Customer]:
    wanted = _ids(ids)
    if not wanted:
        return {}
    return {c.id: c for c in await db.scalars(select(Customer).where(Customer.id.in_(wanted)))}


async def services_by_id(db: AsyncSession, ids: Iterable[UUID | None]) -> dict[UUID, Service]:
    wanted = _ids(ids)
    if not wanted:
        return {}
    return {s.id: s for s in await db.scalars(select(Service).where(Service.id.in_(wanted)))}


async def get_site_any(db: AsyncSession, site_id: UUID) -> Site | None:
    """A site even if it was switched off or deleted later (an old request still shows where it was)."""
    return await db.scalar(select(Site).where(Site.id == site_id))


async def active_staff_users(db: AsyncSession) -> Sequence[User]:
    """People a request can be assigned to: active, not deleted staff users, by name."""
    rows = await db.scalars(
        select(User)
        .where(User.user_type == "staff", User.is_active.is_(True), User.deleted_at.is_(None))
        .order_by(User.first_name, User.last_name)
    )
    return rows.all()


# --- timeline ------------------------------------------------------------------------------------------


async def last_event_at(db: AsyncSession, request_id: UUID) -> datetime | None:
    return await db.scalar(select(func.max(RequestEvent.at)).where(RequestEvent.request_id == request_id))


async def list_events(db: AsyncSession, request_id: UUID) -> Sequence[RequestEvent]:
    rows = await db.scalars(
        select(RequestEvent).where(RequestEvent.request_id == request_id).order_by(RequestEvent.at)
    )
    return rows.all()
