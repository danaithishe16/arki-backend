"""Time helpers. All timestamps are stored and compared in UTC."""

from datetime import UTC, date, datetime, timedelta, timezone

# Ethiopia is UTC+3 all year (no daylight saving), so a fixed offset is exact and needs no tz database.
ADDIS_ABABA = timezone(timedelta(hours=3), "EAT")


def utcnow() -> datetime:
    return datetime.now(UTC)


def today_local() -> date:
    """Today's date in Ethiopia. Use for business dates such as "is this price valid today"."""
    return datetime.now(ADDIS_ABABA).date()


def as_utc(value: datetime | None) -> datetime | None:
    """Treat naive datetimes (SQLite returns them) as UTC so comparisons with `utcnow()` work."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)
