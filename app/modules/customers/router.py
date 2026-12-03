"""HTTP routes for Customers. Contract: docs/api.md ("Customers"); rules: docs/customers.md.

Permissions: arki.customers.customer.read / create / update / merge / export, arki.customers.asset.update.
Fixed paths (/duplicates, /export, /import, /merge) are declared before /{customer_id} so they match first.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from fastapi import status as http_status

from app.core.client import client_info
from app.core.deps import DB, CurrentUser
from app.core.pagination import Page, PageParams, page_params
from app.core.permissions import require_permission
from app.core.time import today_local
from app.modules.customers import repository as repo
from app.modules.customers import service
from app.modules.customers.schemas import (
    AssetCreate,
    AssetOut,
    AssetUpdate,
    ContactCreate,
    ContactOut,
    ContactUpdate,
    CustomerCreate,
    CustomerOut,
    CustomerStatus,
    CustomerType,
    CustomerUpdate,
    DuplicateCheck,
    DuplicateGroup,
    DuplicateMatch,
    ImportResult,
    MergeRequest,
    MergeResult,
    SiteCreate,
    SiteOut,
    SiteUpdate,
)

router = APIRouter()

READ = "arki.customers.customer.read"
CREATE = "arki.customers.customer.create"
UPDATE = "arki.customers.customer.update"
MERGE = "arki.customers.customer.merge"
EXPORT = "arki.customers.customer.export"
ASSET_UPDATE = "arki.customers.asset.update"

customers = APIRouter(prefix="/customers", tags=["Customers"])


@customers.get("", response_model=Page[CustomerOut])
async def list_customers(
    db: DB,
    _: CurrentUser = Depends(require_permission(READ)),
    paging: PageParams = Depends(page_params),
    q: str | None = Query(None, description="Search name, code, phone, email or TIN"),
    type: CustomerType | None = None,  # noqa: A002  (query parameter name in the API)
    status: CustomerStatus | None = None,
    region: str | None = None,
    city: str | None = None,
) -> Page:
    rows, total = await repo.list_customers(
        db,
        q=q,
        customer_type=type,
        status=status,
        region=region,
        city=city,
        offset=paging.offset,
        limit=paging.page_size,
    )
    return Page(
        items=[CustomerOut.model_validate(c) for c in rows],
        total=total,
        page=paging.page,
        page_size=paging.page_size,
    )


@customers.post("", response_model=CustomerOut, status_code=http_status.HTTP_201_CREATED)
async def create_customer(
    body: CustomerCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(CREATE)),
) -> CustomerOut:
    """Errors: CUSTOMER_DUPLICATE (409, `details.matches`) unless `allow_duplicate` is true."""
    return CustomerOut.model_validate(await service.create_customer(db, actor, body, client_info(request)))


@customers.post("/check-duplicates", response_model=list[DuplicateMatch])
async def check_duplicates(
    body: DuplicateCheck, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> list[DuplicateMatch]:
    """Call while staff type a new customer: returns existing customers with the same phone, email or TIN,
    or a similar name, and why each matched."""
    return await service.check_duplicates(db, body)


@customers.get("/duplicates", response_model=list[DuplicateGroup])
async def duplicate_groups(
    db: DB, _: CurrentUser = Depends(require_permission(MERGE))
) -> list[DuplicateGroup]:
    """Groups of customers sharing a phone, email or TIN: the list to clean up with /merge."""
    return await service.duplicate_groups(db)


@customers.post("/merge", response_model=MergeResult)
async def merge_customers(
    body: MergeRequest,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(MERGE)),
) -> MergeResult:
    """Keeps `target_id`, moves the contacts and sites of `source_id` to it, removes the source.
    Errors: MERGE_SAME_CUSTOMER (422), MERGE_BOTH_HAVE_LOGINS (409), NOT_FOUND (404)."""
    target, contacts, sites = await service.merge_customers(
        db, actor, body.source_id, body.target_id, client_info(request)
    )
    return MergeResult(target=CustomerOut.model_validate(target), moved_contacts=contacts, moved_sites=sites)


@customers.get("/export", response_class=Response)
async def export_customers(
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(EXPORT)),
    q: str | None = None,
    type: CustomerType | None = None,  # noqa: A002
    status: CustomerStatus | None = None,
    region: str | None = None,
    city: str | None = None,
) -> Response:
    """CSV download of the customers matching the filters (same filters as the list)."""
    body = await service.export_csv(
        db, actor, client_info(request), q=q, customer_type=type, status=status, region=region, city=city
    )
    filename = f"customers-{today_local().isoformat()}.csv"
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@customers.post("/import", response_model=ImportResult)
async def import_customers(
    db: DB,
    request: Request,
    file: UploadFile = File(..., description="CSV UTF-8, header row required"),
    dry_run: bool = Query(True, description="true = only check the file; false = create the customers"),
    actor: CurrentUser = Depends(require_permission(CREATE)),
) -> ImportResult:
    """Upload a CSV. Check first with dry_run=true, then send again with dry_run=false. All or nothing.
    Errors: IMPORT_INVALID_FILE (422), IMPORT_TOO_LARGE (413)."""
    content = await file.read()
    return await service.import_csv(db, actor, content, dry_run=dry_run, client=client_info(request))


@customers.get("/{customer_id}", response_model=CustomerOut)
async def get_customer(
    customer_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> CustomerOut:
    return CustomerOut.model_validate(await service.get_customer(db, customer_id))


@customers.put("/{customer_id}", response_model=CustomerOut)
async def update_customer(
    customer_id: UUID,
    body: CustomerUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> CustomerOut:
    """Send only the fields to change. Set `status` to `inactive` instead of deleting.
    Errors: CUSTOMER_DUPLICATE (409) if the new phone, email or TIN belongs to another customer."""
    customer = await service.update_customer(db, actor, customer_id, body, client_info(request))
    return CustomerOut.model_validate(customer)


# --- contacts ------------------------------------------------------------------------------------------


@customers.get("/{customer_id}/contacts", response_model=list[ContactOut])
async def list_contacts(
    customer_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> list[ContactOut]:
    """Primary contact first."""
    return [ContactOut.model_validate(c) for c in await service.list_contacts(db, customer_id)]


@customers.post(
    "/{customer_id}/contacts", response_model=ContactOut, status_code=http_status.HTTP_201_CREATED
)
async def add_contact(
    customer_id: UUID,
    body: ContactCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> ContactOut:
    """`is_primary: true` makes this the only primary contact."""
    contact = await service.add_contact(db, actor, customer_id, body, client_info(request))
    return ContactOut.model_validate(contact)


@customers.put("/{customer_id}/contacts/{contact_id}", response_model=ContactOut)
async def update_contact(
    customer_id: UUID,
    contact_id: UUID,
    body: ContactUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> ContactOut:
    contact = await service.update_contact(db, actor, customer_id, contact_id, body, client_info(request))
    return ContactOut.model_validate(contact)


@customers.delete("/{customer_id}/contacts/{contact_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def remove_contact(
    customer_id: UUID,
    contact_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> None:
    await service.remove_contact(db, actor, customer_id, contact_id, client_info(request))


# --- sites of a customer -------------------------------------------------------------------------------


@customers.get("/{customer_id}/sites", response_model=list[SiteOut])
async def list_sites(
    customer_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> list[SiteOut]:
    """Active sites first."""
    return [SiteOut.model_validate(s) for s in await service.list_sites(db, customer_id)]


@customers.post("/{customer_id}/sites", response_model=SiteOut, status_code=http_status.HTTP_201_CREATED)
async def add_site(
    customer_id: UUID,
    body: SiteCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> SiteOut:
    return SiteOut.model_validate(await service.add_site(db, actor, customer_id, body, client_info(request)))


# ------------------------------------------------------------------------------------------------------
# Sites and assets (by site id)
# ------------------------------------------------------------------------------------------------------

sites = APIRouter(prefix="/sites", tags=["Customers"])


@sites.get("/{site_id}", response_model=SiteOut)
async def get_site(site_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))) -> SiteOut:
    return SiteOut.model_validate(await service.get_site(db, site_id))


@sites.put("/{site_id}", response_model=SiteOut)
async def update_site(
    site_id: UUID,
    body: SiteUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(UPDATE)),
) -> SiteOut:
    """Send only the fields to change; `is_active: false` switches the site off."""
    return SiteOut.model_validate(await service.update_site(db, actor, site_id, body, client_info(request)))


@sites.get("/{site_id}/assets", response_model=list[AssetOut])
async def list_assets(
    site_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(READ))
) -> list[AssetOut]:
    return [AssetOut.model_validate(a) for a in await service.list_assets(db, site_id)]


@sites.post("/{site_id}/assets", response_model=AssetOut, status_code=http_status.HTTP_201_CREATED)
async def add_asset(
    site_id: UUID,
    body: AssetCreate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(ASSET_UPDATE)),
) -> AssetOut:
    return AssetOut.model_validate(await service.add_asset(db, actor, site_id, body, client_info(request)))


@sites.put("/{site_id}/assets/{asset_id}", response_model=AssetOut)
async def update_asset(
    site_id: UUID,
    asset_id: UUID,
    body: AssetUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(ASSET_UPDATE)),
) -> AssetOut:
    """Send only the fields to change; `is_active: false` switches the asset off."""
    asset = await service.update_asset(db, actor, site_id, asset_id, body, client_info(request))
    return AssetOut.model_validate(asset)


for sub in (customers, sites):
    router.include_router(sub)
