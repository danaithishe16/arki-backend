"""Business logic for CMS. Routers call these functions; they call the repository, audit, and commit.

Rules (docs/cms.md):
- A section has a `draft` (what staff edit) and `published` (what the website shows). Saving only changes
  the draft; publishing copies it to `published`, adds one to `version` and keeps a copy in section_versions.
- Section content is checked against content.SECTION_SCHEMAS; errors use the standard VALIDATION_ERROR shape
  with fields like `content.items.0.title`.
- Media files are recognised by their first bytes (PNG, JPEG, WebP only) and cannot be deleted while a
  section's draft or published content uses their URL.
- Contact messages: honeypot field, at most 5 per IP per 10 minutes; staff mark them read / archived.
"""

import json
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.client import ClientInfo
from app.core.config import settings
from app.core.deps import CurrentUser
from app.core.errors import AppError, Conflict, NotFound
from app.core.time import utcnow
from app.modules.cms import repository as repo
from app.modules.cms.content import SECTION_SCHEMAS
from app.modules.cms.models import FormSubmission, Media, SectionVersion, SiteSection
from app.modules.cms.schemas import (
    ContactMessage,
    MediaOut,
    MessageCounts,
    MessageOut,
    SectionOut,
    SectionVersionOut,
)
from app.modules.identity import repository as identity_repo

CONTACT_LIMIT = 5  # messages per IP ...
CONTACT_WINDOW_MINUTES = 10  # ... in this many minutes
MAX_VERSIONS = 30

# Recognised by magic bytes, never by the file name or the browser's content type.
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"

# --- helpers -------------------------------------------------------------------------------------------


async def _audit(
    db: AsyncSession,
    actor: CurrentUser,
    client: ClientInfo,
    action: str,
    entity: str,
    entity_id: UUID | str,
    before: dict | None = None,
    after: dict | None = None,
) -> None:
    await record_audit(
        db,
        actor_id=actor.id,
        action=action,
        entity=entity,
        entity_id=entity_id,
        before=before,
        after=after,
        ip=client.ip,
    )


def _media_dir() -> Path:
    path = Path(settings.media_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def media_url(file_name: str) -> str:
    return f"/media/{file_name}"


# --- sections ------------------------------------------------------------------------------------------


def _check_key(key: str) -> None:
    if key not in SECTION_SCHEMAS:
        raise NotFound("Section")


async def _get_section(db: AsyncSession, key: str) -> SiteSection:
    _check_key(key)
    section = await repo.get_section(db, key)
    if section is None:
        raise NotFound("Section")
    return section


def validate_content(key: str, content: dict[str, Any]) -> dict[str, Any]:
    """Check `content` against the section's schema. Errors: VALIDATION_ERROR 422 with every problem."""
    try:
        model = SECTION_SCHEMAS[key].model_validate(content)
    except ValidationError as exc:
        errors = [
            {
                "field": ".".join(["content", *(str(p) for p in e.get("loc", ()))]),
                "message": e.get("msg", "").removeprefix("Value error, "),
                "type": e.get("type"),
            }
            for e in exc.errors()
        ]
        raise AppError("VALIDATION_ERROR", "Invalid request", 422, {"errors": errors}) from exc
    return model.model_dump(mode="json")


async def section_out(db: AsyncSession, sections: list[SiteSection]) -> list[SectionOut]:
    names = await identity_repo.user_names(db, [u for s in sections for u in (s.published_by, s.updated_by)])
    return [
        SectionOut(
            key=s.key,
            draft=s.draft,
            published=s.published,
            version=s.version,
            has_draft_changes=s.draft != s.published,
            published_at=s.published_at,
            published_by_name=names.get(s.published_by) if s.published_by else None,
            updated_at=s.updated_at,
            updated_by_name=names.get(s.updated_by) if s.updated_by else None,
        )
        for s in sections
    ]


async def list_sections(db: AsyncSession) -> list[SectionOut]:
    return await section_out(db, list(await repo.list_sections(db)))


async def get_section(db: AsyncSession, key: str) -> SectionOut:
    return (await section_out(db, [await _get_section(db, key)]))[0]


async def _commit_section(db: AsyncSession, section: SiteSection) -> SectionOut:
    await db.commit()
    await db.refresh(section)
    return (await section_out(db, [section]))[0]


async def save_section(
    db: AsyncSession, actor: CurrentUser, key: str, content: dict[str, Any], client: ClientInfo
) -> SectionOut:
    """Create the section or replace its draft. The website does not change until it is published."""
    _check_key(key)
    draft = validate_content(key, content)
    section = await repo.get_section(db, key)
    if section is None:
        section = SiteSection(key=key, draft=draft, version=0, created_by=actor.id, updated_by=actor.id)
        db.add(section)
    else:
        section.draft = draft
        section.updated_by = actor.id
        section.updated_at = utcnow()
    await db.flush()
    await _audit(db, actor, client, "cms.section_save", "cms_section", key)
    return await _commit_section(db, section)


async def publish_section(db: AsyncSession, actor: CurrentUser, key: str, client: ClientInfo) -> SectionOut:
    """Make the draft live. Errors: NOT_FOUND (never saved), NOTHING_TO_PUBLISH 409 (draft == published)."""
    section = await _get_section(db, key)
    if section.draft == section.published:
        raise Conflict("NOTHING_TO_PUBLISH", "The draft is already published")
    now = utcnow()
    section.published = dict(section.draft)
    section.version += 1
    section.published_at = now
    section.published_by = actor.id
    db.add(
        SectionVersion(
            section_key=key,
            version=section.version,
            content=section.published,
            published_at=now,
            published_by=actor.id,
        )
    )
    await _audit(
        db, actor, client, "cms.section_publish", "cms_section", key, after={"version": section.version}
    )
    return await _commit_section(db, section)


async def discard_draft(db: AsyncSession, actor: CurrentUser, key: str, client: ClientInfo) -> None:
    """Throw the draft away: back to the published content, or remove a never-published section."""
    section = await _get_section(db, key)
    if section.published is None:
        await repo.delete_section(db, section)
        after = {"removed": True}
    else:
        section.draft = dict(section.published)
        section.updated_by = actor.id
        section.updated_at = utcnow()
        after = {"version": section.version}
    await _audit(db, actor, client, "cms.section_discard", "cms_section", key, after=after)
    await db.commit()


async def list_versions(db: AsyncSession, key: str) -> list[SectionVersionOut]:
    await _get_section(db, key)
    versions = list(await repo.list_versions(db, key, MAX_VERSIONS))
    names = await identity_repo.user_names(db, (v.published_by for v in versions))
    return [
        SectionVersionOut(
            version=v.version,
            content=v.content,
            published_at=v.published_at,
            published_by_name=names.get(v.published_by) if v.published_by else None,
        )
        for v in versions
    ]


async def restore_version(
    db: AsyncSession, actor: CurrentUser, key: str, version: int, client: ClientInfo
) -> SectionOut:
    """Copy an earlier published version into the draft (publish it to make it live)."""
    section = await _get_section(db, key)
    old = await repo.get_version(db, key, version)
    if old is None:
        raise NotFound("Version")
    section.draft = dict(old.content)
    section.updated_by = actor.id
    section.updated_at = utcnow()
    await _audit(db, actor, client, "cms.section_restore", "cms_section", key, after={"version": version})
    return await _commit_section(db, section)


async def published_content(db: AsyncSession) -> dict[str, dict[str, Any]]:
    return {s.key: s.published for s in await repo.list_sections(db) if s.published is not None}


async def draft_content(db: AsyncSession) -> dict[str, dict[str, Any]]:
    return {s.key: s.draft for s in await repo.list_sections(db)}


# --- media ---------------------------------------------------------------------------------------------


def to_media_out(media: Media) -> MediaOut:
    return MediaOut(
        id=media.id,
        url=media_url(media.file_name),
        original_name=media.original_name,
        content_type=media.content_type,
        size=media.size,
        alt=media.alt,
        created_at=media.created_at,
    )


def detect_image(data: bytes) -> tuple[str, str]:
    """(content type, extension) from the first bytes. Error: MEDIA_TYPE 422 for anything else."""
    if data.startswith(PNG_MAGIC):
        return "image/png", ".png"
    if data.startswith(JPEG_MAGIC):
        return "image/jpeg", ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    raise AppError("MEDIA_TYPE", "Only PNG, JPEG or WebP images", 422)


def _clean_alt(alt: str | None) -> str | None:
    alt = (alt or "").strip()
    return alt or None


async def get_media(db: AsyncSession, media_id: UUID) -> Media:
    media = await repo.get_media(db, media_id)
    if media is None:
        raise NotFound("Media")
    return media


async def upload_media(
    db: AsyncSession,
    actor: CurrentUser,
    data: bytes,
    original_name: str | None,
    alt: str | None,
    client: ClientInfo,
) -> Media:
    """Save an image to the media folder. Errors: MEDIA_TOO_LARGE 413, MEDIA_TYPE 422."""
    if len(data) > settings.media_max_bytes:
        raise AppError(
            "MEDIA_TOO_LARGE",
            f"The file is larger than {settings.media_max_bytes:,} bytes",
            413,
            {"max_bytes": settings.media_max_bytes},
        )
    content_type, ext = detect_image(data)
    file_name = uuid.uuid4().hex + ext
    media = Media(
        file_name=file_name,
        original_name=(Path(original_name or "").name or f"image{ext}")[:255],
        content_type=content_type,
        size=len(data),
        alt=_clean_alt(alt),
        created_at=utcnow(),
        created_by=actor.id,
        updated_by=actor.id,
    )
    db.add(media)
    await db.flush()
    await _audit(
        db, actor, client, "cms.media_upload", "cms_media", media.id,
        after={"file_name": file_name, "original_name": media.original_name, "size": media.size},
    )  # fmt: skip
    path = _media_dir() / file_name
    path.write_bytes(data)
    try:
        await db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    await db.refresh(media)
    return media


async def update_media(
    db: AsyncSession, actor: CurrentUser, media_id: UUID, alt: str | None, client: ClientInfo
) -> Media:
    media = await get_media(db, media_id)
    before = {"alt": media.alt}
    media.alt = _clean_alt(alt)
    media.updated_by = actor.id
    media.updated_at = utcnow()
    await _audit(db, actor, client, "cms.media_update", "cms_media", media.id, before, {"alt": media.alt})
    await db.commit()
    await db.refresh(media)
    return media


async def delete_media(db: AsyncSession, actor: CurrentUser, media_id: UUID, client: ClientInfo) -> None:
    """Soft-delete the row and remove the file. Error: MEDIA_IN_USE 409 (`details.sections`)."""
    media = await get_media(db, media_id)
    url = media_url(media.file_name)
    used_in = [
        s.key
        for s in await repo.list_sections(db)
        if url in json.dumps(s.draft) or (s.published is not None and url in json.dumps(s.published))
    ]
    if used_in:
        raise Conflict("MEDIA_IN_USE", "The image is used on the website", {"sections": used_in})
    media.deleted_at = utcnow()
    media.updated_by = actor.id
    await _audit(
        db, actor, client, "cms.media_delete", "cms_media", media.id,
        before={"file_name": media.file_name, "original_name": media.original_name},
    )  # fmt: skip
    await db.commit()
    (Path(settings.media_dir) / media.file_name).unlink(missing_ok=True)


# --- contact messages ----------------------------------------------------------------------------------


async def receive_contact(db: AsyncSession, data: ContactMessage, client: ClientInfo) -> None:
    """Store a website message. Bots that fill the honeypot get the same answer but nothing is saved.
    Error: TOO_MANY_MESSAGES 429 after CONTACT_LIMIT messages from one IP within the window."""
    if data.website.strip():
        return
    now = utcnow()
    if client.ip:
        since = now - timedelta(minutes=CONTACT_WINDOW_MINUTES)
        if await repo.count_recent_messages(db, client.ip, since) >= CONTACT_LIMIT:
            raise AppError("TOO_MANY_MESSAGES", "Too many messages. Please try again in a few minutes.", 429)
    db.add(
        FormSubmission(
            name=data.name.strip(),
            email=str(data.email).lower(),
            phone=data.phone.strip() or None,
            subject=data.subject.strip() or None,
            message=data.message.strip(),
            status="new",
            ip=client.ip,
            created_at=now,
        )
    )
    await db.commit()


async def messages_out(db: AsyncSession, messages: list[FormSubmission]) -> list[MessageOut]:
    names = await identity_repo.user_names(db, (m.read_by for m in messages))
    return [
        MessageOut(
            id=m.id,
            name=m.name,
            email=m.email,
            phone=m.phone,
            subject=m.subject,
            message=m.message,
            status=m.status,
            created_at=m.created_at,
            read_at=m.read_at,
            read_by_name=names.get(m.read_by) if m.read_by else None,
        )
        for m in messages
    ]


async def get_message(db: AsyncSession, message_id: UUID) -> FormSubmission:
    message = await repo.get_message(db, message_id)
    if message is None:
        raise NotFound("Message")
    return message


async def message_counts(db: AsyncSession) -> MessageCounts:
    counts = await repo.count_messages_by_status(db)
    return MessageCounts(
        new=counts.get("new", 0), read=counts.get("read", 0), archived=counts.get("archived", 0)
    )


async def update_message(
    db: AsyncSession, actor: CurrentUser, message_id: UUID, status: str, client: ClientInfo
) -> FormSubmission:
    """Set the status. The first move to read / archived records who read it and when."""
    message = await get_message(db, message_id)
    before = {"status": message.status}
    message.status = status
    if status in ("read", "archived") and message.read_at is None:
        message.read_at = utcnow()
        message.read_by = actor.id
    message.updated_by = actor.id
    message.updated_at = utcnow()
    await _audit(
        db, actor, client, "cms.message_update", "cms_message", message.id, before, {"status": status}
    )
    await db.commit()
    await db.refresh(message)
    return message


async def delete_message(db: AsyncSession, actor: CurrentUser, message_id: UUID, client: ClientInfo) -> None:
    message = await get_message(db, message_id)
    message.deleted_at = utcnow()
    message.updated_by = actor.id
    await _audit(
        db, actor, client, "cms.message_delete", "cms_message", message.id, before={"status": message.status}
    )
    await db.commit()
