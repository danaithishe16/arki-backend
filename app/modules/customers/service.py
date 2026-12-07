"""Business logic for Customers. Routers call these functions; they call the repository, audit, and commit.

Rules (docs/customers.md):
- `code` (CUS-2026-00001) is given by the system, numbered per fiscal year, and never changes.
- Phone, email and TIN identify a customer: creating a second customer with one of them is refused
  (409 CUSTOMER_DUPLICATE) unless the caller says `allow_duplicate`. Duplicates are fixed by merging.
- Customers are never hard-deleted: they become `inactive`, or are merged into another customer.
- Contacts are removed with a soft delete; sites and assets are switched off with `is_active`.
"""

import csv
import io
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.client import ClientInfo
from app.core.deps import CurrentUser
from app.core.errors import AppError, Conflict, NotFound
from app.core.fiscal import next_number
from app.core.time import today_local, utcnow
from app.modules.customers import repository as repo
from app.modules.customers.models import Asset, Customer, CustomerContact, Site
from app.modules.customers.schemas import (
    AssetCreate,
    AssetUpdate,
    ContactCreate,
    ContactUpdate,
    CustomerCreate,
    CustomerSummary,
    CustomerUpdate,
    DuplicateCheck,
    DuplicateGroup,
    DuplicateMatch,
    ImportResult,
    ImportRowError,
    SiteCreate,
    SiteUpdate,
)

# Fields that may be cleared with `null` in an update; for every other field `null` means "no change".
CUSTOMER_NULLABLE = {
    "tin", "email", "region", "city", "subcity", "woreda", "kebele", "address_line",
    "account_manager_id", "notes",
}  # fmt: skip
CONTACT_NULLABLE = {"role", "phone", "email"}
SITE_NULLABLE = {
    "region", "city", "subcity", "woreda", "kebele", "address_line", "landmark", "latitude", "longitude",
}  # fmt: skip
ASSET_NULLABLE = {"capacity_m3", "material", "installed_on"}

EXPORT_COLUMNS = [
    "code", "type", "name", "phone", "email", "tin", "region", "city", "subcity", "woreda", "kebele",
    "address_line", "preferred_channel", "language", "status", "source", "created_at",
]  # fmt: skip
IMPORT_COLUMNS = [
    "type", "name", "phone", "email", "tin", "region", "city", "subcity", "woreda", "kebele",
    "address_line", "preferred_channel", "language", "notes",
]  # fmt: skip
IMPORT_MAX_ROWS = 5000
IMPORT_MAX_BYTES = 2 * 1024 * 1024

# --- helpers -------------------------------------------------------------------------------------------


def _changed(data: Any, nullable: set[str]) -> dict[str, Any]:
    """The fields the client sent, without `null` on fields that must keep a value."""
    sent = data.model_dump(exclude_unset=True)
    return {k: v for k, v in sent.items() if v is not None or k in nullable}


def _snapshot(obj: Any, fields: list[str]) -> dict[str, Any]:
    out = {}
    for f in fields:
        value = getattr(obj, f)
        out[f] = value if value is None or isinstance(value, bool | int | str) else str(value)
    return out


CUSTOMER_AUDIT = ["code", "type", "name", "phone", "email", "tin", "status", "city", "account_manager_id"]
CONTACT_AUDIT = ["name", "role", "phone", "email", "is_primary"]
SITE_AUDIT = ["name", "city", "subcity", "woreda", "address_line", "is_active"]
ASSET_AUDIT = ["asset_type", "name", "capacity_m3", "material", "is_active"]


async def _audit(
    db: AsyncSession,
    actor: CurrentUser | None,
    client: ClientInfo | None,
    action: str,
    entity: str,
    entity_id: UUID | str,
    before: dict | None = None,
    after: dict | None = None,
) -> None:
    await record_audit(
        db,
        actor_id=actor.id if actor else None,
        action=action,
        entity=entity,
        entity_id=entity_id,
        before=before,
        after=after,
        ip=client.ip if client else None,
    )


async def get_customer(db: AsyncSession, customer_id: UUID) -> Customer:
    customer = await repo.get_customer(db, customer_id)
    if customer is None:
        raise NotFound("Customer")
    return customer


def _reasons(c: Customer, phone: str | None, email: str | None, tin: str | None, name: str | None) -> list:
    reasons = []
    if phone and c.phone == phone:
        reasons.append("phone")
    if email and c.email == email:
        reasons.append("email")
    if tin and c.tin == tin:
        reasons.append("tin")
    if name and len(name.strip()) >= 3 and name.strip().lower() in c.name.lower():
        reasons.append("name")
    return reasons


async def _refuse_duplicates(
    db: AsyncSession, phone: str | None, email: str | None, tin: str | None, exclude_id: UUID | None = None
) -> None:
    """409 CUSTOMER_DUPLICATE when the phone, email or TIN already belongs to another customer."""
    matches = await repo.find_matches(db, phone=phone, email=email, tin=tin, exclude_id=exclude_id)
    if matches:
        raise Conflict(
            "CUSTOMER_DUPLICATE",
            "Another customer already has this phone, email or TIN",
            {
                "matches": [
                    DuplicateMatch(
                        customer=CustomerSummary.model_validate(c),
                        reasons=_reasons(c, phone, email, tin, None),
                    ).model_dump(mode="json")
                    for c in matches
                ]
            },
        )


# --- customers -----------------------------------------------------------------------------------------


def _new_customer(data: CustomerCreate, code: str, actor: CurrentUser | None) -> Customer:
    fields = data.model_dump(exclude={"allow_duplicate"})
    return Customer(code=code, created_by=actor.id if actor else None, **fields)


async def create_customer(
    db: AsyncSession, actor: CurrentUser, data: CustomerCreate, client: ClientInfo
) -> Customer:
    if not data.allow_duplicate:
        await _refuse_duplicates(db, data.phone, data.email, data.tin)
    code = await next_number(db, "customer", "CUS", today_local())
    customer = _new_customer(data, code, actor)
    db.add(customer)
    await db.flush()
    await _audit(
        db,
        actor,
        client,
        "customer.create",
        "customer",
        customer.id,
        after=_snapshot(customer, CUSTOMER_AUDIT),
    )
    await db.commit()
    await db.refresh(customer)
    return customer


async def find_by_phone(db: AsyncSession, phone: str) -> Customer | None:
    """The first live customer with this (normalised) phone, or None."""
    matches = await repo.find_matches(db, phone=phone, limit=1)
    return matches[0] if matches else None


async def create_web_lead(db: AsyncSession, data: CustomerCreate, client: ClientInfo | None) -> Customer:
    """Create a customer from a website booking: no signed-in user and no duplicate question (the caller
    has already looked the phone up). Same numbering and audit row as `create_customer`, but does not
    commit, so the booking and its new customer are saved together."""
    code = await next_number(db, "customer", "CUS", today_local())
    customer = _new_customer(data, code, None)
    db.add(customer)
    await db.flush()
    await _audit(
        db,
        None,
        client,
        "customer.create",
        "customer",
        customer.id,
        after=_snapshot(customer, CUSTOMER_AUDIT),
    )
    return customer


async def update_customer(
    db: AsyncSession, actor: CurrentUser, customer_id: UUID, data: CustomerUpdate, client: ClientInfo
) -> Customer:
    customer = await get_customer(db, customer_id)
    changes = _changed(data, CUSTOMER_NULLABLE)
    identity = {k: changes[k] for k in ("phone", "email", "tin") if changes.get(k)}
    identity = {k: v for k, v in identity.items() if v != getattr(customer, k)}
    if identity:
        await _refuse_duplicates(
            db, identity.get("phone"), identity.get("email"), identity.get("tin"), customer.id
        )
    before = _snapshot(customer, CUSTOMER_AUDIT)
    for key, value in changes.items():
        setattr(customer, key, value)
    if customer.preferred_channel == "email" and not customer.email:
        raise AppError("VALIDATION_ERROR", "email is required when preferred_channel is email", 422)
    customer.updated_by = actor.id
    await _audit(
        db,
        actor,
        client,
        "customer.update",
        "customer",
        customer.id,
        before,
        _snapshot(customer, CUSTOMER_AUDIT),
    )
    await db.commit()
    await db.refresh(customer)
    return customer


# --- duplicates and merge ------------------------------------------------------------------------------


async def check_duplicates(db: AsyncSession, data: DuplicateCheck) -> list[DuplicateMatch]:
    matches = await repo.find_matches(db, phone=data.phone, email=data.email, tin=data.tin, name=data.name)
    return [
        DuplicateMatch(
            customer=CustomerSummary.model_validate(c),
            reasons=_reasons(c, data.phone, data.email, data.tin, data.name),
        )
        for c in matches
    ]


async def duplicate_groups(db: AsyncSession) -> list[DuplicateGroup]:
    """Every phone, email and TIN that more than one live customer has, with those customers."""
    groups: list[DuplicateGroup] = []
    for column in ("phone", "email", "tin"):
        values = await repo.duplicate_values(db, column)
        if not values:
            continue
        by_value: dict[str, list[CustomerSummary]] = {v: [] for v in values}
        for c in await repo.customers_with(db, column, values):
            by_value[getattr(c, column)].append(CustomerSummary.model_validate(c))
        groups += [DuplicateGroup(match_on=column, value=v, customers=cs) for v, cs in by_value.items()]
    return groups


MERGE_FILL = [
    "tin", "email", "region", "city", "subcity", "woreda", "kebele", "address_line", "account_manager_id",
    "user_id",
]  # fmt: skip


async def merge_customers(
    db: AsyncSession, actor: CurrentUser, source_id: UUID, target_id: UUID, client: ClientInfo
) -> tuple[Customer, int, int]:
    """Move the source's contacts and sites to the target, copy fields the target is missing, then remove
    the source (soft delete, `merged_into_id` = target). Requests and invoices follow in later steps."""
    if source_id == target_id:
        raise AppError("MERGE_SAME_CUSTOMER", "Choose two different customers", 422)
    source = await get_customer(db, source_id)
    target = await get_customer(db, target_id)
    if source.user_id and target.user_id and source.user_id != target.user_id:
        raise Conflict("MERGE_BOTH_HAVE_LOGINS", "Both customers have a portal login; remove one first")
    before = {"source": _snapshot(source, CUSTOMER_AUDIT), "target": _snapshot(target, CUSTOMER_AUDIT)}
    filled = []
    for field in MERGE_FILL:
        if getattr(target, field) is None and getattr(source, field) is not None:
            setattr(target, field, getattr(source, field))
            filled.append(field)
    if source.notes:
        target.notes = f"{target.notes}\n\n{source.notes}" if target.notes else source.notes
    moved_contacts, moved_sites = await repo.move_children(db, source.id, target.id)
    source.merged_into_id = target.id
    source.status = "inactive"
    source.deleted_at = utcnow()
    source.updated_by = target.updated_by = actor.id
    await _audit(
        db, actor, client, "customer.merge", "customer", target.id, before,
        {"merged": source.code, "into": target.code, "filled": filled,
         "moved_contacts": moved_contacts, "moved_sites": moved_sites},
    )  # fmt: skip
    await db.commit()
    await db.refresh(target)
    return target, moved_contacts, moved_sites


# --- contacts ------------------------------------------------------------------------------------------


async def list_contacts(db: AsyncSession, customer_id: UUID) -> list[CustomerContact]:
    await get_customer(db, customer_id)
    return list(await repo.list_contacts(db, customer_id))


async def add_contact(
    db: AsyncSession, actor: CurrentUser, customer_id: UUID, data: ContactCreate, client: ClientInfo
) -> CustomerContact:
    await get_customer(db, customer_id)
    if data.is_primary:
        await repo.clear_primary_contact(db, customer_id)
    contact = CustomerContact(customer_id=customer_id, created_by=actor.id, **data.model_dump())
    db.add(contact)
    await db.flush()
    await _audit(
        db,
        actor,
        client,
        "customer.contact.create",
        "customer",
        customer_id,
        after=_snapshot(contact, CONTACT_AUDIT),
    )
    await db.commit()
    await db.refresh(contact)
    return contact


async def _get_contact(db: AsyncSession, customer_id: UUID, contact_id: UUID) -> CustomerContact:
    contact = await repo.get_contact(db, customer_id, contact_id)
    if contact is None:
        raise NotFound("Contact")
    return contact


async def update_contact(
    db: AsyncSession,
    actor: CurrentUser,
    customer_id: UUID,
    contact_id: UUID,
    data: ContactUpdate,
    client: ClientInfo,
) -> CustomerContact:
    contact = await _get_contact(db, customer_id, contact_id)
    before = _snapshot(contact, CONTACT_AUDIT)
    changes = _changed(data, CONTACT_NULLABLE)
    if changes.get("is_primary"):
        await repo.clear_primary_contact(db, customer_id, keep_id=contact.id)
    for key, value in changes.items():
        setattr(contact, key, value)
    if not contact.phone and not contact.email:
        raise AppError("VALIDATION_ERROR", "phone or email is required", 422)
    contact.updated_by = actor.id
    await _audit(
        db,
        actor,
        client,
        "customer.contact.update",
        "customer",
        customer_id,
        before,
        _snapshot(contact, CONTACT_AUDIT),
    )
    await db.commit()
    await db.refresh(contact)
    return contact


async def remove_contact(
    db: AsyncSession, actor: CurrentUser, customer_id: UUID, contact_id: UUID, client: ClientInfo
) -> None:
    contact = await _get_contact(db, customer_id, contact_id)
    contact.deleted_at = utcnow()
    contact.updated_by = actor.id
    await _audit(
        db,
        actor,
        client,
        "customer.contact.delete",
        "customer",
        customer_id,
        before=_snapshot(contact, CONTACT_AUDIT),
    )
    await db.commit()


# --- sites ---------------------------------------------------------------------------------------------


async def list_sites(db: AsyncSession, customer_id: UUID) -> list[Site]:
    await get_customer(db, customer_id)
    return list(await repo.list_sites(db, customer_id))


async def add_site(
    db: AsyncSession, actor: CurrentUser, customer_id: UUID, data: SiteCreate, client: ClientInfo
) -> Site:
    await get_customer(db, customer_id)
    site = Site(customer_id=customer_id, created_by=actor.id, is_active=True, **data.model_dump())
    db.add(site)
    await db.flush()
    await _audit(
        db, actor, client, "customer.site.create", "site", site.id, after=_snapshot(site, SITE_AUDIT)
    )
    await db.commit()
    await db.refresh(site)
    return site


async def get_site(db: AsyncSession, site_id: UUID) -> Site:
    site = await repo.get_site(db, site_id)
    if site is None:
        raise NotFound("Site")
    return site


async def update_site(
    db: AsyncSession, actor: CurrentUser, site_id: UUID, data: SiteUpdate, client: ClientInfo
) -> Site:
    site = await get_site(db, site_id)
    before = _snapshot(site, SITE_AUDIT)
    for key, value in _changed(data, SITE_NULLABLE).items():
        setattr(site, key, value)
    if (site.latitude is None) != (site.longitude is None):
        raise AppError("VALIDATION_ERROR", "Send both latitude and longitude, or neither", 422)
    site.updated_by = actor.id
    await _audit(
        db, actor, client, "customer.site.update", "site", site.id, before, _snapshot(site, SITE_AUDIT)
    )
    await db.commit()
    await db.refresh(site)
    return site


# --- assets --------------------------------------------------------------------------------------------


async def list_assets(db: AsyncSession, site_id: UUID) -> list[Asset]:
    await get_site(db, site_id)
    return list(await repo.list_assets(db, site_id))


async def add_asset(
    db: AsyncSession, actor: CurrentUser, site_id: UUID, data: AssetCreate, client: ClientInfo
) -> Asset:
    await get_site(db, site_id)
    asset = Asset(site_id=site_id, created_by=actor.id, is_active=True, **data.model_dump())
    db.add(asset)
    await db.flush()
    await _audit(
        db, actor, client, "customer.asset.create", "asset", asset.id, after=_snapshot(asset, ASSET_AUDIT)
    )
    await db.commit()
    await db.refresh(asset)
    return asset


async def update_asset(
    db: AsyncSession, actor: CurrentUser, site_id: UUID, asset_id: UUID, data: AssetUpdate, client: ClientInfo
) -> Asset:
    asset = await repo.get_asset(db, site_id, asset_id)
    if asset is None:
        raise NotFound("Asset")
    before = _snapshot(asset, ASSET_AUDIT)
    for key, value in _changed(data, ASSET_NULLABLE).items():
        setattr(asset, key, value)
    asset.updated_by = actor.id
    await _audit(
        db, actor, client, "customer.asset.update", "asset", asset.id, before, _snapshot(asset, ASSET_AUDIT)
    )
    await db.commit()
    await db.refresh(asset)
    return asset


# --- export / import -----------------------------------------------------------------------------------


async def export_csv(
    db: AsyncSession,
    actor: CurrentUser,
    client: ClientInfo,
    *,
    q: str | None,
    customer_type: str | None,
    status: str | None,
    region: str | None,
    city: str | None,
) -> str:
    """Customers matching the filters as CSV (UTF-8 with BOM so Excel shows Amharic correctly)."""
    rows, total = await repo.list_customers(
        db, q=q, customer_type=customer_type, status=status, region=region, city=city
    )
    buffer = io.StringIO()
    buffer.write("﻿")
    writer = csv.writer(buffer)
    writer.writerow(EXPORT_COLUMNS)
    for c in rows:
        writer.writerow(["" if getattr(c, col) is None else getattr(c, col) for col in EXPORT_COLUMNS])
    filters = {"q": q, "type": customer_type, "status": status, "region": region, "city": city}
    await _audit(
        db, actor, client, "customer.export", "customer", "export",
        after={"rows": total, "filters": {k: v for k, v in filters.items() if v}},
    )  # fmt: skip
    await db.commit()
    return buffer.getvalue()


def _first_error(exc: ValidationError) -> str:
    err = exc.errors()[0]
    field = ".".join(str(p) for p in err.get("loc", ()))
    message = err.get("msg", "invalid").removeprefix("Value error, ")
    return f"{field}: {message}" if field else message


async def import_csv(
    db: AsyncSession, actor: CurrentUser, content: bytes, *, dry_run: bool, client: ClientInfo
) -> ImportResult:
    """Create customers from a CSV file (columns: IMPORT_COLUMNS; `type`, `name`, `phone` required).

    All or nothing: if any row has an error, nothing is created and every error is listed. Rows whose
    phone, email or TIN already exists (in the database or earlier in the file) are skipped, not errors.
    With `dry_run` the file is only checked.
    """
    if len(content) > IMPORT_MAX_BYTES:
        raise AppError("IMPORT_TOO_LARGE", "The file is larger than 2 MB", 413)
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AppError("IMPORT_INVALID_FILE", "Save the file as CSV UTF-8", 422) from exc
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip() for h in reader.fieldnames or []]
    reader.fieldnames = header
    missing = [c for c in ("type", "name", "phone") if c not in header]
    unknown = [c for c in header if c not in IMPORT_COLUMNS]
    if missing or unknown:
        raise AppError(
            "IMPORT_INVALID_FILE",
            "The header row is wrong",
            422,
            {"missing": missing, "unknown": unknown, "allowed": IMPORT_COLUMNS},
        )

    errors: list[ImportRowError] = []
    to_create: list[CustomerCreate] = []
    skipped = 0
    seen: set[tuple[str, str]] = set()
    for line, row in enumerate(reader, start=2):
        if line - 1 > IMPORT_MAX_ROWS:
            raise AppError("IMPORT_TOO_LARGE", f"More than {IMPORT_MAX_ROWS} rows", 413)
        values = {k: (v or "").strip() for k, v in row.items() if k}
        if not any(values.values()):
            continue  # blank line
        data = {k: v for k, v in values.items() if v} | {"source": "import"}
        try:
            customer = CustomerCreate.model_validate(data)
        except ValidationError as exc:
            errors.append(ImportRowError(row=line, message=_first_error(exc)))
            continue
        keys = {(k, getattr(customer, k)) for k in ("phone", "email", "tin") if getattr(customer, k)}
        if keys & seen or await repo.find_matches(
            db, phone=customer.phone, email=customer.email, tin=customer.tin
        ):
            skipped += 1
            continue
        seen |= keys
        to_create.append(customer)

    if dry_run or errors:
        return ImportResult(dry_run=dry_run, created=0, skipped_duplicates=skipped, errors=errors)
    for data in to_create:
        code = await next_number(db, "customer", "CUS", today_local())
        db.add(_new_customer(data, code, actor))
    await db.flush()
    await _audit(
        db, actor, client, "customer.import", "customer", "import",
        after={"created": len(to_create), "skipped_duplicates": skipped},
    )  # fmt: skip
    await db.commit()
    return ImportResult(dry_run=False, created=len(to_create), skipped_duplicates=skipped, errors=[])
