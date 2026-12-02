"""Time helpers. All timestamps are stored and compared in UTC."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime | None) -> datetime | None:
    """Treat naive datetimes (SQLite returns them) as UTC so comparisons with `utcnow()` work."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)
