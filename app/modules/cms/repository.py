"""Database access for CMS. Only this layer builds SQLAlchemy queries; nothing here commits."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.cms.models import FormSubmission, Media, SectionVersion, SiteSection

# --- sections ------------------------------------------------------------------------------------------


async def list_sections(db: AsyncSession) -> Sequence[SiteSection]:
    rows = await db.scalars(
        select(SiteSection).where(SiteSection.deleted_at.is_(None)).order_by(SiteSection.key)
    )
    return rows.all()


async def get_section(db: AsyncSession, key: str) -> SiteSection | None:
    return await db.scalar(
        select(SiteSection).where(SiteSection.key == key, SiteSection.deleted_at.is_(None))
    )


async def delete_section(db: AsyncSession, section: SiteSection) -> None:
    """Hard delete: used only for a section that was never published, so no history is lost."""
    await db.execute(delete(SiteSection).where(SiteSection.id == section.id))


async def list_versions(db: AsyncSession, key: str, limit: int = 30) -> Sequence[SectionVersion]:
    rows = await db.scalars(
        select(SectionVersion)
        .where(SectionVersion.section_key == key)
        .order_by(SectionVersion.version.desc())
        .limit(limit)
    )
    return rows.all()


async def get_version(db: AsyncSession, key: str, version: int) -> SectionVersion | None:
    return await db.scalar(
        select(SectionVersion).where(SectionVersion.section_key == key, SectionVersion.version == version)
    )


# --- media ---------------------------------------------------------------------------------------------


async def list_media(db: AsyncSession, *, offset: int, limit: int) -> tuple[Sequence[Media], int]:
    stmt = select(Media).where(Media.deleted_at.is_(None))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(stmt.order_by(Media.created_at.desc(), Media.id).offset(offset).limit(limit))
    return rows.all(), total


async def get_media(db: AsyncSession, media_id: UUID) -> Media | None:
    return await db.scalar(select(Media).where(Media.id == media_id, Media.deleted_at.is_(None)))


# --- contact messages ----------------------------------------------------------------------------------


async def count_recent_messages(db: AsyncSession, ip: str, since: datetime) -> int:
    """Messages sent from `ip` since `since` (for the contact-form rate limit)."""
    stmt = select(func.count()).where(
        FormSubmission.ip == ip, FormSubmission.created_at >= since, FormSubmission.deleted_at.is_(None)
    )
    return await db.scalar(stmt) or 0


async def list_messages(
    db: AsyncSession, *, status: str | None, q: str | None, offset: int, limit: int
) -> tuple[Sequence[FormSubmission], int]:
    stmt = select(FormSubmission).where(FormSubmission.deleted_at.is_(None))
    if status:
        stmt = stmt.where(FormSubmission.status == status)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                FormSubmission.name.ilike(like),
                FormSubmission.email.ilike(like),
                FormSubmission.subject.ilike(like),
                FormSubmission.message.ilike(like),
            )
        )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(FormSubmission.created_at.desc(), FormSubmission.id).offset(offset).limit(limit)
    )
    return rows.all(), total


async def count_messages_by_status(db: AsyncSession) -> dict[str, int]:
    rows = await db.execute(
        select(FormSubmission.status, func.count())
        .where(FormSubmission.deleted_at.is_(None))
        .group_by(FormSubmission.status)
    )
    return {status: count for status, count in rows.all()}


async def get_message(db: AsyncSession, message_id: UUID) -> FormSubmission | None:
    return await db.scalar(
        select(FormSubmission).where(FormSubmission.id == message_id, FormSubmission.deleted_at.is_(None))
    )
