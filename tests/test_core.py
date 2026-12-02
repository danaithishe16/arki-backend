"""Fiscal-year rules, document numbering and the audit helper."""

from datetime import date

from app.core.fiscal import fiscal_year_bounds, fiscal_year_name, get_or_create_fiscal_year, next_number


def test_fiscal_year_starts_on_8_july() -> None:
    assert fiscal_year_bounds(date(2026, 7, 8)) == (date(2026, 7, 8), date(2027, 7, 7))
    assert fiscal_year_bounds(date(2026, 7, 7)) == (date(2025, 7, 8), date(2026, 7, 7))
    assert fiscal_year_bounds(date(2027, 1, 15)) == (date(2026, 7, 8), date(2027, 7, 7))
    assert fiscal_year_name(date(2026, 7, 8)) == "FY2026/27"
    assert fiscal_year_name(date(2099, 7, 8)) == "FY2099/00"


async def test_fiscal_year_is_created_once(db) -> None:
    first = await get_or_create_fiscal_year(db, date(2026, 9, 1))
    second = await get_or_create_fiscal_year(db, date(2027, 3, 1))
    assert first.id == second.id
    assert first.status == "open"


async def test_numbers_increase_and_restart_each_fiscal_year(db) -> None:
    assert await next_number(db, "service_request", "REQ", date(2026, 8, 1)) == "REQ-2026-00001"
    assert await next_number(db, "service_request", "REQ", date(2026, 9, 1)) == "REQ-2026-00002"
    assert await next_number(db, "invoice", "INV", date(2026, 9, 1)) == "INV-2026-00001"
    assert await next_number(db, "service_request", "REQ", date(2027, 7, 8)) == "REQ-2027-00001"
