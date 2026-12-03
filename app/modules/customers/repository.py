"""Database access for Customers. Only this layer builds SQLAlchemy queries; nothing here commits."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.modules.customers.models import Asset, Customer, CustomerContact, Site

# --- customers -----------------------------------------------------------------------------------------


async def get_customer(db: AsyncSession, customer_id: UUID) -> Customer | None:
    return await db.scalar(select(Customer).where(Customer.id == customer_id, Customer.deleted_at.is_(None)))


async def list_customers(
    db: AsyncSession,
    *,
    q: str | None = None,
    customer_type: str | None = None,
    status: str | None = None,
    region: str | None = None,
    city: str | None = None,
    offset: int = 0,
    limit: int | None = None,
) -> tuple[Sequence[Customer], int]:
    stmt = select(Customer).where(Customer.deleted_at.is_(None))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Customer.name.ilike(like),
                Customer.code.ilike(like),
                Customer.phone.ilike(like),
                Customer.email.ilike(like),
                Customer.tin.ilike(like),
            )
        )
    if customer_type:
        stmt = stmt.where(Customer.type == customer_type)
    if status:
        stmt = stmt.where(Customer.status == status)
    if region:
        stmt = stmt.where(Customer.region.ilike(region))
    if city:
        stmt = stmt.where(Customer.city.ilike(city))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    stmt = stmt.order_by(Customer.created_at.desc(), Customer.code.desc()).offset(offset)
    if limit is not None:
        stmt = stmt.limit(limit)
    return (await db.scalars(stmt)).all(), total


async def find_matches(
    db: AsyncSession,
    *,
    phone: str | None = None,
    email: str | None = None,
    tin: str | None = None,
    name: str | None = None,
    exclude_id: UUID | None = None,
    limit: int = 20,
) -> Sequence[Customer]:
    """Customers with the same phone, email or TIN, or a name that contains / is contained in `name`."""
    conditions = []
    if phone:
        conditions.append(Customer.phone == phone)
    if email:
        conditions.append(Customer.email == email)
    if tin:
        conditions.append(Customer.tin == tin)
    if name and len(name.strip()) >= 3:
        conditions.append(Customer.name.ilike(f"%{name.strip()}%"))
    if not conditions:
        return []
    stmt = select(Customer).where(or_(*conditions), Customer.deleted_at.is_(None))
    if exclude_id is not None:
        stmt = stmt.where(Customer.id != exclude_id)
    return (await db.scalars(stmt.order_by(Customer.code).limit(limit))).all()


async def duplicate_values(db: AsyncSession, column_name: str, limit: int = 100) -> Sequence[str]:
    """Values of `phone`, `email` or `tin` that more than one live customer has."""
    column = getattr(Customer, column_name)
    rows = await db.scalars(
        select(column)
        .where(Customer.deleted_at.is_(None), column.is_not(None))
        .group_by(column)
        .having(func.count() > 1)
        .order_by(column)
        .limit(limit)
    )
    return rows.all()


async def customers_with(db: AsyncSession, column_name: str, values: Sequence[str]) -> Sequence[Customer]:
    column = getattr(Customer, column_name)
    rows = await db.scalars(
        select(Customer)
        .where(column.in_(values), Customer.deleted_at.is_(None))
        .order_by(column, Customer.code)
    )
    return rows.all()


async def move_children(db: AsyncSession, source_id: UUID, target_id: UUID) -> tuple[int, int]:
    """Re-point the source's contacts and sites (and so their assets) to the target. Returns the counts."""
    contacts = await db.execute(
        update(CustomerContact)
        .where(CustomerContact.customer_id == source_id, CustomerContact.deleted_at.is_(None))
        .values(customer_id=target_id, is_primary=False, updated_at=utcnow())
    )
    sites = await db.execute(
        update(Site)
        .where(Site.customer_id == source_id, Site.deleted_at.is_(None))
        .values(customer_id=target_id, updated_at=utcnow())
    )
    return contacts.rowcount or 0, sites.rowcount or 0


# --- contacts ------------------------------------------------------------------------------------------


async def list_contacts(db: AsyncSession, customer_id: UUID) -> Sequence[CustomerContact]:
    rows = await db.scalars(
        select(CustomerContact)
        .where(CustomerContact.customer_id == customer_id, CustomerContact.deleted_at.is_(None))
        .order_by(CustomerContact.is_primary.desc(), CustomerContact.name)
    )
    return rows.all()


async def get_contact(db: AsyncSession, customer_id: UUID, contact_id: UUID) -> CustomerContact | None:
    return await db.scalar(
        select(CustomerContact).where(
            CustomerContact.id == contact_id,
            CustomerContact.customer_id == customer_id,
            CustomerContact.deleted_at.is_(None),
        )
    )


async def clear_primary_contact(db: AsyncSession, customer_id: UUID, keep_id: UUID | None = None) -> None:
    stmt = update(CustomerContact).where(
        CustomerContact.customer_id == customer_id, CustomerContact.is_primary.is_(True)
    )
    if keep_id is not None:
        stmt = stmt.where(CustomerContact.id != keep_id)
    await db.execute(stmt.values(is_primary=False))


# --- sites ---------------------------------------------------------------------------------------------


async def list_sites(db: AsyncSession, customer_id: UUID) -> Sequence[Site]:
    rows = await db.scalars(
        select(Site)
        .where(Site.customer_id == customer_id, Site.deleted_at.is_(None))
        .order_by(Site.is_active.desc(), Site.name)
    )
    return rows.all()


async def get_site(db: AsyncSession, site_id: UUID) -> Site | None:
    return await db.scalar(select(Site).where(Site.id == site_id, Site.deleted_at.is_(None)))


# --- assets --------------------------------------------------------------------------------------------


async def list_assets(db: AsyncSession, site_id: UUID) -> Sequence[Asset]:
    rows = await db.scalars(
        select(Asset)
        .where(Asset.site_id == site_id, Asset.deleted_at.is_(None))
        .order_by(Asset.is_active.desc(), Asset.name)
    )
    return rows.all()


async def get_asset(db: AsyncSession, site_id: UUID, asset_id: UUID) -> Asset | None:
    return await db.scalar(
        select(Asset).where(Asset.id == asset_id, Asset.site_id == site_id, Asset.deleted_at.is_(None))
    )
