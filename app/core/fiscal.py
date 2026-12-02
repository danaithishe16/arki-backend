"""Fiscal-year rules and document numbering.

Arki follows the Ethiopian fiscal year: 8 July (Hamle 1) to 7 July of the next year. Every business record
stores `fiscal_year_id`, derived from its business date with `get_or_create_fiscal_year`.
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.models import FiscalYear, NumberSequence

FY_START_MONTH, FY_START_DAY = 7, 8


def fiscal_year_bounds(on: date) -> tuple[date, date]:
    """Return (start, end) of the fiscal year containing `on`. 2026-07-08 → (2026-07-08, 2027-07-07)."""
    start_year = on.year if (on.month, on.day) >= (FY_START_MONTH, FY_START_DAY) else on.year - 1
    return date(start_year, FY_START_MONTH, FY_START_DAY), date(
        start_year + 1, FY_START_MONTH, FY_START_DAY - 1
    )


def fiscal_year_name(start: date) -> str:
    """FY2026/27 for the year starting 2026-07-08."""
    return f"FY{start.year}/{(start.year + 1) % 100:02d}"


async def get_or_create_fiscal_year(db: AsyncSession, on: date) -> FiscalYear:
    """Find the fiscal year for a date, creating it (status `open`) the first time it is needed.

    Does not commit; the caller's transaction does.
    """
    start, end = fiscal_year_bounds(on)
    fiscal_year = await db.scalar(select(FiscalYear).where(FiscalYear.start_date == start))
    if fiscal_year is None:
        fiscal_year = FiscalYear(name=fiscal_year_name(start), start_date=start, end_date=end)
        db.add(fiscal_year)
        await db.flush()
    return fiscal_year


async def next_number(db: AsyncSession, doc_type: str, prefix: str, on: date) -> str:
    """Next document number for `doc_type` in the fiscal year of `on`, e.g. `REQ-2026-00001`.

    The sequence row is locked (`SELECT ... FOR UPDATE` on PostgreSQL) so two requests never get the same
    number. Numbering restarts at 1 in each fiscal year. Does not commit.
    """
    fiscal_year = await get_or_create_fiscal_year(db, on)
    sequence = await db.scalar(
        select(NumberSequence)
        .where(NumberSequence.doc_type == doc_type, NumberSequence.fiscal_year_id == fiscal_year.id)
        .with_for_update()
    )
    if sequence is None:
        sequence = NumberSequence(
            doc_type=doc_type, fiscal_year_id=fiscal_year.id, prefix=prefix, next_value=1
        )
        db.add(sequence)
    value = sequence.next_value
    sequence.next_value = value + 1
    await db.flush()
    return f"{sequence.prefix}-{fiscal_year.start_date.year}-{value:05d}"
