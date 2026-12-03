"""HTTP routes for CMS and public website content. Contract: docs/api.md ("CMS and public website");
rules: docs/cms.md.

Permissions: arki.cms.page.update (edit sections, media), arki.cms.content.publish (publish),
arki.cms.message.read / update (contact inbox). Public routes need no login and write no audit rows.
Fixed paths (/messages/counts) are declared before /{id} so they match first.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi import status as http_status

from app.core.client import client_info
from app.core.config import settings
from app.core.deps import DB, CurrentUser
from app.core.pagination import Page, PageParams, page_params
from app.core.permissions import require_permission
from app.modules.cms import repository as repo
from app.modules.cms import service
from app.modules.cms.schemas import (
    ContactMessage,
    MediaOut,
    MediaUpdate,
    MessageCounts,
    MessageOut,
    MessageStatus,
    MessageUpdate,
    SectionOut,
    SectionSave,
    SectionVersionOut,
    SiteContentOut,
)

router = APIRouter(tags=["CMS"])

PAGE_UPDATE = "arki.cms.page.update"
PUBLISH = "arki.cms.content.publish"
MESSAGE_READ = "arki.cms.message.read"
MESSAGE_UPDATE = "arki.cms.message.update"

# --- public --------------------------------------------------------------------------------------------


@router.get("/public/site-content", response_model=SiteContentOut)
async def site_content(db: DB, response: Response) -> SiteContentOut:
    """Published content of every section that has been published, keyed by section."""
    response.headers["Cache-Control"] = "public, max-age=60"
    return SiteContentOut(sections=await service.published_content(db))


@router.post("/public/contact", status_code=http_status.HTTP_202_ACCEPTED)
async def submit_contact(body: ContactMessage, db: DB, request: Request) -> dict:
    """Receives the website contact form (frontend/components/arki-site.tsx -> formEndpoint) and stores it
    in the contact inbox. Error: TOO_MANY_MESSAGES 429 (5 per IP per 10 minutes).

    TODO(notifications): raise the `contact.received` notification event.
    """
    await service.receive_contact(db, body, client_info(request))
    return {"status": "received"}


# --- sections ------------------------------------------------------------------------------------------

cms = APIRouter(prefix="/cms", tags=["CMS"])


@cms.get("/sections", response_model=list[SectionOut])
async def list_sections(db: DB, _: CurrentUser = Depends(require_permission(PAGE_UPDATE))) -> list:
    """Every saved section (sections never saved are not listed)."""
    return await service.list_sections(db)


@cms.get("/sections/{key}", response_model=SectionOut)
async def get_section(
    key: str, db: DB, _: CurrentUser = Depends(require_permission(PAGE_UPDATE))
) -> SectionOut:
    """Error: NOT_FOUND 404 for an unknown key or a section never saved."""
    return await service.get_section(db, key)


@cms.put("/sections/{key}", response_model=SectionOut)
async def save_section(
    key: str,
    body: SectionSave,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(PAGE_UPDATE)),
) -> SectionOut:
    """Save the draft (the whole section). The website changes only after publish.
    Errors: NOT_FOUND 404 (unknown key), VALIDATION_ERROR 422 (fields like `content.items.0.title`)."""
    return await service.save_section(db, actor, key, body.content, client_info(request))


@cms.post("/sections/{key}/publish", response_model=SectionOut)
async def publish_section(
    key: str, db: DB, request: Request, actor: CurrentUser = Depends(require_permission(PUBLISH))
) -> SectionOut:
    """Make the draft live. Errors: NOT_FOUND 404, NOTHING_TO_PUBLISH 409."""
    return await service.publish_section(db, actor, key, client_info(request))


@cms.post("/sections/{key}/discard", status_code=http_status.HTTP_204_NO_CONTENT)
async def discard_draft(
    key: str, db: DB, request: Request, actor: CurrentUser = Depends(require_permission(PAGE_UPDATE))
) -> None:
    """Back to the published content; a section never published is removed."""
    await service.discard_draft(db, actor, key, client_info(request))


@cms.get("/sections/{key}/versions", response_model=list[SectionVersionOut])
async def list_versions(key: str, db: DB, _: CurrentUser = Depends(require_permission(PAGE_UPDATE))) -> list:
    """Published versions, newest first (at most 30)."""
    return await service.list_versions(db, key)


@cms.post("/sections/{key}/versions/{version}/restore", response_model=SectionOut)
async def restore_version(
    key: str,
    version: int,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(PAGE_UPDATE)),
) -> SectionOut:
    """Copy that version into the draft; publish to make it live."""
    return await service.restore_version(db, actor, key, version, client_info(request))


@cms.get("/preview", response_model=SiteContentOut)
async def preview(db: DB, _: CurrentUser = Depends(require_permission(PAGE_UPDATE))) -> SiteContentOut:
    """Drafts of every saved section, to show the website as it will look after publishing."""
    return SiteContentOut(sections=await service.draft_content(db))


# --- media ---------------------------------------------------------------------------------------------


@cms.get("/media", response_model=Page[MediaOut])
async def list_media(
    db: DB,
    _: CurrentUser = Depends(require_permission(PAGE_UPDATE)),
    paging: PageParams = Depends(page_params),
) -> Page:
    """Newest first."""
    rows, total = await repo.list_media(db, offset=paging.offset, limit=paging.page_size)
    return Page(
        items=[service.to_media_out(m) for m in rows],
        total=total,
        page=paging.page,
        page_size=paging.page_size,
    )


@cms.post("/media", response_model=MediaOut, status_code=http_status.HTTP_201_CREATED)
async def upload_media(
    db: DB,
    request: Request,
    file: UploadFile = File(..., description="PNG, JPEG or WebP image"),
    alt: str | None = Form(None, max_length=300),
    actor: CurrentUser = Depends(require_permission(PAGE_UPDATE)),
) -> MediaOut:
    """Upload an image (multipart: `file`, optional `alt`). Errors: MEDIA_TOO_LARGE 413, MEDIA_TYPE 422."""
    data = await file.read(settings.media_max_bytes + 1)
    media = await service.upload_media(db, actor, data, file.filename, alt, client_info(request))
    return service.to_media_out(media)


@cms.put("/media/{media_id}", response_model=MediaOut)
async def update_media(
    media_id: UUID,
    body: MediaUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(PAGE_UPDATE)),
) -> MediaOut:
    """Change the alternative text."""
    media = await service.update_media(db, actor, media_id, body.alt, client_info(request))
    return service.to_media_out(media)


@cms.delete("/media/{media_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_media(
    media_id: UUID, db: DB, request: Request, actor: CurrentUser = Depends(require_permission(PAGE_UPDATE))
) -> None:
    """Error: MEDIA_IN_USE 409 (`details.sections`) while a draft or published section uses the image."""
    await service.delete_media(db, actor, media_id, client_info(request))


# --- contact messages ----------------------------------------------------------------------------------


@cms.get("/messages", response_model=Page[MessageOut])
async def list_messages(
    db: DB,
    _: CurrentUser = Depends(require_permission(MESSAGE_READ)),
    paging: PageParams = Depends(page_params),
    status: MessageStatus | None = None,
    q: str | None = Query(None, description="Search name, email, subject or message"),
) -> Page:
    """Newest first."""
    rows, total = await repo.list_messages(
        db, status=status, q=q, offset=paging.offset, limit=paging.page_size
    )
    return Page(
        items=await service.messages_out(db, list(rows)),
        total=total,
        page=paging.page,
        page_size=paging.page_size,
    )


@cms.get("/messages/counts", response_model=MessageCounts)
async def message_counts(db: DB, _: CurrentUser = Depends(require_permission(MESSAGE_READ))) -> MessageCounts:
    """Number of messages per status, for the inbox tabs."""
    return await service.message_counts(db)


@cms.get("/messages/{message_id}", response_model=MessageOut)
async def get_message(
    message_id: UUID, db: DB, _: CurrentUser = Depends(require_permission(MESSAGE_READ))
) -> MessageOut:
    return (await service.messages_out(db, [await service.get_message(db, message_id)]))[0]


@cms.put("/messages/{message_id}", response_model=MessageOut)
async def update_message(
    message_id: UUID,
    body: MessageUpdate,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(MESSAGE_UPDATE)),
) -> MessageOut:
    """Set `status` (new | read | archived)."""
    message = await service.update_message(db, actor, message_id, body.status, client_info(request))
    return (await service.messages_out(db, [message]))[0]


@cms.delete("/messages/{message_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_message(
    message_id: UUID,
    db: DB,
    request: Request,
    actor: CurrentUser = Depends(require_permission(MESSAGE_UPDATE)),
) -> None:
    await service.delete_message(db, actor, message_id, client_info(request))


router.include_router(cms)
