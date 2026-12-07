"""Database access for Services. Only this layer builds SQLAlchemy queries; nothing here commits."""

from collections.abc import Sequence
from datetime import date
from uuid import UUID

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.services.models import PriceItem, Service, ServiceFormSchema

# --- services ------------------------------------------------------------------------------------------


async def get_service(db: AsyncSession, service_id: UUID) -> Service | None:
    return await db.scalar(select(Service).where(Service.id == service_id, Service.deleted_at.is_(None)))


async def get_service_by_code(db: AsyncSession, code: str) -> Service | None:
    return await db.scalar(select(Service).where(Service.code == code, Service.deleted_at.is_(None)))


async def list_services(
    db: AsyncSession,
    *,
    q: str | None = None,
    category: str | None = None,
    is_active: bool | None = None,
    offset: int = 0,
    limit: int | None = None,
) -> tuple[Sequence[Service], int]:
    stmt = select(Service).where(Service.deleted_at.is_(None))
    if q:
        # The JSON names are searched as text, so English and Amharic names both match.
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Service.code.ilike(like),
                cast(Service.name, Text).ilike(like),
                cast(Service.short_name, Text).ilike(like),
            )
        )
    if category:
        stmt = stmt.where(Service.category == category)
    if is_active is not None:
        stmt = stmt.where(Service.is_active.is_(is_active))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    stmt = stmt.order_by(Service.display_order, Service.code).offset(offset)
    if limit is not None:
        stmt = stmt.limit(limit)
    return (await db.scalars(stmt)).all(), total


# --- form schemas --------------------------------------------------------------------------------------


async def current_form(db: AsyncSession, service_id: UUID) -> ServiceFormSchema | None:
    return await db.scalar(
        select(ServiceFormSchema).where(
            ServiceFormSchema.service_id == service_id, ServiceFormSchema.is_current.is_(True)
        )
    )


async def current_forms(db: AsyncSession, service_ids: Sequence[UUID]) -> dict[UUID, ServiceFormSchema]:
    """Current form of each service in one query (avoids one query per service on list pages)."""
    if not service_ids:
        return {}
    rows = await db.scalars(
        select(ServiceFormSchema).where(
            ServiceFormSchema.service_id.in_(service_ids), ServiceFormSchema.is_current.is_(True)
        )
    )
    return {r.service_id: r for r in rows}


async def get_form_version(db: AsyncSession, service_id: UUID, version: int) -> ServiceFormSchema | None:
    return await db.scalar(
        select(ServiceFormSchema).where(
            ServiceFormSchema.service_id == service_id, ServiceFormSchema.version == version
        )
    )


async def list_form_versions(db: AsyncSession, service_id: UUID) -> Sequence[ServiceFormSchema]:
    rows = await db.scalars(
        select(ServiceFormSchema)
        .where(ServiceFormSchema.service_id == service_id)
        .order_by(ServiceFormSchema.version.desc())
    )
    return rows.all()


async def max_form_version(db: AsyncSession, service_id: UUID) -> int:
    value = await db.scalar(
        select(func.max(ServiceFormSchema.version)).where(ServiceFormSchema.service_id == service_id)
    )
    return value or 0


# --- price items ---------------------------------------------------------------------------------------


def _current_price_filter(today: date) -> tuple:
    """A price is current when active, not deleted, and today is inside [valid_from, valid_to]."""
    return (
        PriceItem.is_active.is_(True),
        PriceItem.deleted_at.is_(None),
        PriceItem.valid_from <= today,
        or_(PriceItem.valid_to.is_(None), PriceItem.valid_to >= today),
    )


async def list_price_items(db: AsyncSession, service_id: UUID) -> Sequence[PriceItem]:
    """Every price item of a service, past, current and future (admin view)."""
    rows = await db.scalars(
        select(PriceItem)
        .where(PriceItem.service_id == service_id, PriceItem.deleted_at.is_(None))
        .order_by(PriceItem.display_order, PriceItem.valid_from.desc())
    )
    return rows.all()


async def current_prices(
    db: AsyncSession, service_ids: Sequence[UUID], today: date
) -> dict[UUID, list[PriceItem]]:
    """Today's prices for many services in one query, grouped by service id."""
    result: dict[UUID, list[PriceItem]] = {sid: [] for sid in service_ids}
    if not service_ids:
        return result
    rows = await db.scalars(
        select(PriceItem)
        .where(PriceItem.service_id.in_(service_ids), *_current_price_filter(today))
        .order_by(PriceItem.display_order, PriceItem.valid_from.desc())
    )
    for row in rows:
        result[row.service_id].append(row)
    return result


async def get_price_item(db: AsyncSession, service_id: UUID, price_id: UUID) -> PriceItem | None:
    return await db.scalar(
        select(PriceItem).where(
            PriceItem.id == price_id, PriceItem.service_id == service_id, PriceItem.deleted_at.is_(None)
        )
    )
