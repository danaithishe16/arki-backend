"""Business logic for Services. Routers call these functions; they call the repository, audit, and commit.

Rules (docs/services.md):
- A service `code` is permanent; services are switched off, never deleted.
- Saving a booking form never edits an old version: it adds version n+1 and makes it current.
- Price items are switched off (`is_active=false`), never deleted, because quotes and invoices copy them.
"""

import json
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from importlib import resources
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.client import ClientInfo
from app.core.deps import CurrentUser
from app.core.errors import AppError, Conflict, NotFound
from app.core.time import today_local
from app.modules.services import repository as repo
from app.modules.services.forms import FormSchemaDef
from app.modules.services.models import PriceItem, Service, ServiceFormSchema
from app.modules.services.schemas import (
    PriceItemCreate,
    PriceItemOut,
    PriceItemUpdate,
    PublicPriceOut,
    PublicServiceOut,
    ServiceCreate,
    ServiceOut,
    ServiceUpdate,
)

CENT = Decimal("0.01")

# --- helpers -------------------------------------------------------------------------------------------


def price_with_vat(item: PriceItem) -> Decimal:
    """unit_price × (1 + vat_rate/100), rounded to the cent (half up, as on Ethiopian invoices)."""
    return (item.unit_price * (1 + item.vat_rate / 100)).quantize(CENT, rounding=ROUND_HALF_UP)


def is_current_price(item: PriceItem) -> bool:
    today = today_local()
    return (
        item.is_active
        and item.deleted_at is None
        and item.valid_from <= today
        and (item.valid_to is None or item.valid_to >= today)
    )


def to_price_out(item: PriceItem) -> PriceItemOut:
    return PriceItemOut(
        id=item.id,
        service_id=item.service_id,
        name=item.name,
        unit=item.unit,
        unit_price=item.unit_price,
        vat_rate=item.vat_rate,
        price_with_vat=price_with_vat(item),
        valid_from=item.valid_from,
        valid_to=item.valid_to,
        display_order=item.display_order,
        is_active=item.is_active,
        is_current=is_current_price(item),
    )


def to_service_out(service: Service, form: ServiceFormSchema | None) -> ServiceOut:
    out = ServiceOut.model_validate(service)
    out.form_version = form.version if form else None
    return out


def _service_snapshot(s: Service) -> dict[str, Any]:
    return {
        "code": s.code,
        "category": s.category,
        "name": s.name,
        "is_recurring": s.is_recurring,
        "default_interval_days": s.default_interval_days,
        "display_order": s.display_order,
        "is_active": s.is_active,
    }


def _price_snapshot(p: PriceItem) -> dict[str, Any]:
    return {
        "name": p.name,
        "unit": p.unit,
        "unit_price": str(p.unit_price),
        "vat_rate": str(p.vat_rate),
        "valid_from": p.valid_from.isoformat(),
        "valid_to": p.valid_to.isoformat() if p.valid_to else None,
        "is_active": p.is_active,
    }


def _dump_text(value: Any) -> Any:
    """Pydantic LocalizedText (or a list of them) -> plain JSON for the JSON columns."""
    if isinstance(value, list):
        return [v.model_dump(exclude_none=True) for v in value]
    if hasattr(value, "model_dump"):
        return value.model_dump(exclude_none=True)
    return value


SERVICE_NULLABLE = {"summary", "default_interval_days"}
PRICE_NULLABLE = {"valid_to"}


def _changed_keys(data: Any, nullable: set[str]) -> list[str]:
    """Fields the client sent. `null` is only accepted for columns that may be empty; for the others it
    means "no change" (so a form that sends every field cannot wipe a required value)."""
    sent = data.model_dump(exclude_unset=True)
    return [k for k, v in sent.items() if v is not None or k in nullable]


async def _get_service_or_404(db: AsyncSession, service_id: UUID) -> Service:
    service = await repo.get_service(db, service_id)
    if service is None:
        raise NotFound("Service")
    return service


# --- services ------------------------------------------------------------------------------------------


async def create_service(
    db: AsyncSession, actor: CurrentUser, data: ServiceCreate, client: ClientInfo
) -> ServiceOut:
    if await repo.get_service_by_code(db, data.code):
        raise Conflict("SERVICE_CODE_EXISTS", f"A service with code '{data.code}' already exists")
    service = Service(
        code=data.code,
        category=data.category,
        name=_dump_text(data.name),
        short_name=_dump_text(data.short_name),
        summary=_dump_text(data.summary),
        provides=_dump_text(data.provides),
        benefits=_dump_text(data.benefits),
        is_recurring=data.is_recurring,
        default_interval_days=data.default_interval_days,
        display_order=data.display_order,
        is_active=True,
        created_by=actor.id,
    )
    db.add(service)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor.id,
        action="service.create",
        entity="service",
        entity_id=service.id,
        after=_service_snapshot(service),
        ip=client.ip,
    )
    await db.commit()
    await db.refresh(service)
    return to_service_out(service, None)


async def get_service(db: AsyncSession, service_id: UUID) -> ServiceOut:
    service = await _get_service_or_404(db, service_id)
    return to_service_out(service, await repo.current_form(db, service_id))


async def list_services(
    db: AsyncSession, *, q: str | None, category: str | None, is_active: bool | None, offset: int, limit: int
) -> tuple[list[ServiceOut], int]:
    rows, total = await repo.list_services(
        db, q=q, category=category, is_active=is_active, offset=offset, limit=limit
    )
    forms = await repo.current_forms(db, [s.id for s in rows])
    return [to_service_out(s, forms.get(s.id)) for s in rows], total


async def update_service(
    db: AsyncSession, actor: CurrentUser, service_id: UUID, data: ServiceUpdate, client: ClientInfo
) -> ServiceOut:
    service = await _get_service_or_404(db, service_id)
    before = _service_snapshot(service)
    for key in _changed_keys(data, SERVICE_NULLABLE):
        setattr(service, key, _dump_text(getattr(data, key)))
    if service.is_recurring and not service.default_interval_days:
        raise AppError("VALIDATION_ERROR", "default_interval_days is required when is_recurring is true", 422)
    service.updated_by = actor.id
    await record_audit(
        db,
        actor_id=actor.id,
        action="service.update",
        entity="service",
        entity_id=service.id,
        before=before,
        after=_service_snapshot(service),
        ip=client.ip,
    )
    await db.commit()
    await db.refresh(service)
    return to_service_out(service, await repo.current_form(db, service_id))


async def set_service_active(
    db: AsyncSession, actor: CurrentUser, service_id: UUID, active: bool, client: ClientInfo
) -> ServiceOut:
    service = await _get_service_or_404(db, service_id)
    if service.is_active != active:
        service.is_active = active
        service.updated_by = actor.id
        await record_audit(
            db,
            actor_id=actor.id,
            action="service.activate" if active else "service.deactivate",
            entity="service",
            entity_id=service.id,
            before={"is_active": not active},
            after={"is_active": active},
            ip=client.ip,
        )
        await db.commit()
        await db.refresh(service)
    return to_service_out(service, await repo.current_form(db, service_id))


# --- form schemas --------------------------------------------------------------------------------------


async def get_current_form(db: AsyncSession, service_id: UUID) -> ServiceFormSchema:
    await _get_service_or_404(db, service_id)
    form = await repo.current_form(db, service_id)
    if form is None:
        raise NotFound("Form schema")
    return form


async def list_form_versions(db: AsyncSession, service_id: UUID) -> list[ServiceFormSchema]:
    await _get_service_or_404(db, service_id)
    return list(await repo.list_form_versions(db, service_id))


async def save_form_schema(
    db: AsyncSession,
    actor: CurrentUser | None,
    service_id: UUID,
    form: FormSchemaDef,
    client: ClientInfo | None,
) -> ServiceFormSchema:
    """Add a new version and make it current. The old version stays (old requests still point at it)."""
    await _get_service_or_404(db, service_id)
    old = await repo.current_form(db, service_id)
    if old is not None:
        old.is_current = False
        # Flush first: the "one current version per service" index would reject two current rows.
        await db.flush()
    version = await repo.max_form_version(db, service_id) + 1
    new = ServiceFormSchema(
        service_id=service_id,
        version=version,
        schema=form.model_dump(exclude_none=True),
        is_current=True,
        created_by=actor.id if actor else None,
    )
    db.add(new)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor.id if actor else None,
        action="service.form_schema.save",
        entity="service",
        entity_id=service_id,
        before={"version": old.version} if old else None,
        after={"version": version, "fields": [f.key for f in form.fields]},
        ip=client.ip if client else None,
    )
    await db.commit()
    return new


# --- price items ---------------------------------------------------------------------------------------


async def list_price_items(db: AsyncSession, service_id: UUID) -> list[PriceItemOut]:
    await _get_service_or_404(db, service_id)
    return [to_price_out(p) for p in await repo.list_price_items(db, service_id)]


async def create_price_item(
    db: AsyncSession, actor: CurrentUser, service_id: UUID, data: PriceItemCreate, client: ClientInfo
) -> PriceItemOut:
    await _get_service_or_404(db, service_id)
    item = PriceItem(
        service_id=service_id,
        name=_dump_text(data.name),
        unit=data.unit,
        unit_price=data.unit_price,
        vat_rate=data.vat_rate,
        valid_from=data.valid_from,
        valid_to=data.valid_to,
        display_order=data.display_order,
        is_active=True,
        created_by=actor.id,
    )
    db.add(item)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor.id,
        action="service.price.create",
        entity="price_item",
        entity_id=item.id,
        after=_price_snapshot(item),
        ip=client.ip,
    )
    await db.commit()
    await db.refresh(item)
    return to_price_out(item)


async def _get_price_or_404(db: AsyncSession, service_id: UUID, price_id: UUID) -> PriceItem:
    item = await repo.get_price_item(db, service_id, price_id)
    if item is None:
        raise NotFound("Price item")
    return item


async def update_price_item(
    db: AsyncSession,
    actor: CurrentUser,
    service_id: UUID,
    price_id: UUID,
    data: PriceItemUpdate,
    client: ClientInfo,
) -> PriceItemOut:
    item = await _get_price_or_404(db, service_id, price_id)
    before = _price_snapshot(item)
    for key in _changed_keys(data, PRICE_NULLABLE):
        setattr(item, key, _dump_text(getattr(data, key)))
    if item.valid_to is not None and item.valid_to < item.valid_from:
        raise AppError("VALIDATION_ERROR", "valid_to must be on or after valid_from", 422)
    item.updated_by = actor.id
    await record_audit(
        db,
        actor_id=actor.id,
        action="service.price.update",
        entity="price_item",
        entity_id=item.id,
        before=before,
        after=_price_snapshot(item),
        ip=client.ip,
    )
    await db.commit()
    await db.refresh(item)
    return to_price_out(item)


async def deactivate_price_item(
    db: AsyncSession, actor: CurrentUser, service_id: UUID, price_id: UUID, client: ClientInfo
) -> None:
    item = await _get_price_or_404(db, service_id, price_id)
    if not item.is_active:
        return
    item.is_active = False
    item.updated_by = actor.id
    await record_audit(
        db,
        actor_id=actor.id,
        action="service.price.deactivate",
        entity="price_item",
        entity_id=item.id,
        before={"is_active": True},
        after={"is_active": False},
        ip=client.ip,
    )
    await db.commit()


# --- public catalogue ----------------------------------------------------------------------------------


def _to_public(service: Service, form: ServiceFormSchema | None, prices: list[PriceItem]) -> PublicServiceOut:
    return PublicServiceOut(
        code=service.code,
        category=service.category,
        name=service.name,
        short_name=service.short_name,
        summary=service.summary,
        provides=service.provides or [],
        benefits=service.benefits or [],
        is_recurring=service.is_recurring,
        default_interval_days=service.default_interval_days,
        form_version=form.version if form else None,
        form=form.schema if form else None,
        prices=[
            PublicPriceOut(
                name=p.name,
                unit=p.unit,
                unit_price=p.unit_price,
                vat_rate=p.vat_rate,
                price_with_vat=price_with_vat(p),
            )
            for p in prices
        ],
    )


async def public_catalogue(db: AsyncSession) -> list[PublicServiceOut]:
    """Active services in display order, with the current form and today's prices.
    Four queries in total: count, services, forms, prices."""
    rows, _ = await repo.list_services(db, is_active=True)
    ids = [s.id for s in rows]
    forms = await repo.current_forms(db, ids)
    prices = await repo.current_prices(db, ids, today_local())
    return [_to_public(s, forms.get(s.id), prices[s.id]) for s in rows]


async def public_service(db: AsyncSession, code: str) -> PublicServiceOut:
    service = await repo.get_service_by_code(db, code)
    if service is None or not service.is_active:
        raise NotFound("Service")
    form = await repo.current_form(db, service.id)
    prices = await repo.current_prices(db, [service.id], today_local())
    return _to_public(service, form, prices[service.id])


# --- seed ----------------------------------------------------------------------------------------------


@dataclass
class SeedResult:
    created: int = 0
    skipped: int = 0


async def seed_services(db: AsyncSession) -> SeedResult:
    """Load services-seed.json: create each service (with its form and prices) whose code does not exist
    yet. Existing services are never changed, so running it twice is safe and admin edits are kept."""
    raw = resources.files("app.modules.services").joinpath("services-seed.json").read_text("utf-8")
    result = SeedResult()
    for entry in json.loads(raw)["services"]:
        if await repo.get_service_by_code(db, entry["code"]):
            result.skipped += 1
            continue
        data = ServiceCreate.model_validate(entry["service"] | {"code": entry["code"]})
        form = FormSchemaDef.model_validate(entry["form"]) if entry.get("form") else None
        prices = [PriceItemCreate.model_validate(p) for p in entry.get("prices", [])]
        service = Service(
            code=data.code,
            category=data.category,
            name=_dump_text(data.name),
            short_name=_dump_text(data.short_name),
            summary=_dump_text(data.summary),
            provides=_dump_text(data.provides),
            benefits=_dump_text(data.benefits),
            is_recurring=data.is_recurring,
            default_interval_days=data.default_interval_days,
            display_order=data.display_order,
            is_active=True,
        )
        db.add(service)
        await db.flush()
        if form is not None:
            db.add(
                ServiceFormSchema(service_id=service.id, version=1, schema=form.model_dump(exclude_none=True))
            )
        for p in prices:
            db.add(
                PriceItem(
                    service_id=service.id,
                    name=_dump_text(p.name),
                    unit=p.unit,
                    unit_price=p.unit_price,
                    vat_rate=p.vat_rate,
                    valid_from=p.valid_from,
                    valid_to=p.valid_to,
                    display_order=p.display_order,
                    is_active=True,
                )
            )
        await record_audit(
            db,
            actor_id=None,
            action="service.seed",
            entity="service",
            entity_id=service.id,
            after=_service_snapshot(service),
        )
        result.created += 1
    await db.commit()
    return result
