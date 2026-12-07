"""HTTP routes for Services. Contract: docs/api.md ("Services"); form format: docs/services.md.

Public (no login): the website's catalogue. Everything else needs a permission:
  arki.services.service.read / create / update, arki.services.form-schema.update,
  arki.services.price-list.update
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.core.client import client_info
from app.core.deps import DB, CurrentUser
from app.core.pagination import Page, PageParams, page_params
from app.core.permissions import require_permission
from app.modules.services import service
from app.modules.services.forms import FormSchemaDef
from app.modules.services.models import ServiceFormSchema
from app.modules.services.schemas import (
    Category,
    FormSchemaOut,
    PriceItemCreate,
    PriceItemOut,
    PriceItemUpdate,
    PublicServiceOut,
    ServiceCreate,
    ServiceOut,
    ServiceUpdate,
)

router = APIRouter()

READ = "arki.services.service.read"
CREATE = "arki.services.service.create"
UPDATE = "arki.services.service.update"
FORM_UPDATE = "arki.services.form-schema.update"
PRICE_UPDATE = "arki.services.price-list.update"


def _form_out(form: ServiceFormSchema) -> FormSchemaOut:
    return FormSchemaOut(
        version=form.version,
        is_current=form.is_current,
        schema=FormSchemaDef.model_validate(form.schema),
        created_by=form.created_by,
        created_at=form.created_at,
    )


# ------------------------------------------------------------------------------------------------------
# Public catalogue (website)
# ------------------------------------------------------------------------------------------------------

public = APIRouter(prefix="/public/services", tags=["Public catalogue"])


@public.get("", response_model=list[PublicServiceOut])
async def public_catalogue(db: DB) -> list[PublicServiceOut]:
    """Active services in display order, with the current booking form and today's prices."""
    return await service.public_catalogue(db)


@public.get("/{code}", response_model=PublicServiceOut)
async def public_service(code: str, db: DB) -> PublicServiceOut:
    """One active service by its code (e.g. `tank-cleaning`). Errors: NOT_FOUND (404)."""
    return await service.public_service(db, code)


# ------------------------------------------------------------------------------------------------------
# Services (admin)
# ------------------------------------------------------------------------------------------------------

admin = APIRouter(prefix="/services", tags=["Services"])


@admin.get("", response_model=Page[ServiceOut])
async def list_services(
    db: DB,
    _: CurrentUser = Depends(require_permission(READ)),
    paging: PageParams = Depends(page_params),
    q: str | None = Query(None, description="Search code, name or short name (English or Amharic)"),
    category: Category | None = None,
    is_active: bool | None = None,
) -> Page:
    items, total = await service.list_services(
        db, q=q, category=category, is_active=is_active, offset=paging.offset, limit=paging.page_size
    )
    return Page(items=items, total=total, page=paging.page, page_size=paging.page_size)


@admin.post("", response_model=ServiceOut, status_code=status.HTTP_201_CREATED)
async def create_service(
    body: ServiceCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(CREATE)),
) -> ServiceOut:
    """Errors: SERVICE_CODE_EXISTS (409)."""
    return await service.create_service(db, actor, body, client_info(request))


@admin.get("/{service_id}", response_model=ServiceOut)
async def get_service(
    service_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> ServiceOut:
    return await service.get_service(db, service_id)


@admin.put("/{service_id}", response_model=ServiceOut)
async def update_service(
    service_id: UUID,
    body: ServiceUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> ServiceOut:
    """Send only the fields to change. `code` cannot change."""
    return await service.update_service(db, actor, service_id, body, client_info(request))


@admin.post("/{service_id}/activate", response_model=ServiceOut)
async def activate_service(
    service_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> ServiceOut:
    return await service.set_service_active(db, actor, service_id, True, client_info(request))


@admin.post("/{service_id}/deactivate", response_model=ServiceOut)
async def deactivate_service(
    service_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> ServiceOut:
    """Hides the service from the website. Existing requests and invoices are not affected."""
    return await service.set_service_active(db, actor, service_id, False, client_info(request))


# --- booking form --------------------------------------------------------------------------------------


@admin.get("/{service_id}/form-schema", response_model=FormSchemaOut)
async def get_form_schema(
    service_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> FormSchemaOut:
    """The current version. Errors: NOT_FOUND (404) when the service has no form yet."""
    return _form_out(await service.get_current_form(db, service_id))


@admin.put("/{service_id}/form-schema", response_model=FormSchemaOut)
async def save_form_schema(
    service_id: UUID,
    body: FormSchemaDef,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(FORM_UPDATE)),
) -> FormSchemaOut:
    """Saves the form as a new version (n+1) and makes it current. Old versions are kept."""
    return _form_out(await service.save_form_schema(db, actor, service_id, body, client_info(request)))


@admin.get("/{service_id}/form-schema/versions", response_model=list[FormSchemaOut])
async def list_form_versions(
    service_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> list[FormSchemaOut]:
    """Every version, newest first."""
    return [_form_out(f) for f in await service.list_form_versions(db, service_id)]


# --- prices --------------------------------------------------------------------------------------------


@admin.get("/{service_id}/price-items", response_model=list[PriceItemOut])
async def list_price_items(
    service_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> list[PriceItemOut]:
    """All price items (past, current, future, inactive). `is_current` marks today's prices."""
    return await service.list_price_items(db, service_id)


@admin.post("/{service_id}/price-items", response_model=PriceItemOut, status_code=status.HTTP_201_CREATED)
async def create_price_item(
    service_id: UUID,
    body: PriceItemCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(PRICE_UPDATE)),
) -> PriceItemOut:
    return await service.create_price_item(db, actor, service_id, body, client_info(request))


@admin.put("/{service_id}/price-items/{price_id}", response_model=PriceItemOut)
async def update_price_item(
    service_id: UUID,
    price_id: UUID,
    body: PriceItemUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(PRICE_UPDATE)),
) -> PriceItemOut:
    """To change a price from a date, prefer ending the old item (valid_to) and adding a new one."""
    return await service.update_price_item(db, actor, service_id, price_id, body, client_info(request))


@admin.delete("/{service_id}/price-items/{price_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_price_item(
    service_id: UUID,
    price_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(PRICE_UPDATE)),
) -> None:
    """Switches the price off (it is kept for history, never deleted)."""
    await service.deactivate_price_item(db, actor, service_id, price_id, client_info(request))


for sub in (public, admin):
    router.include_router(sub)
