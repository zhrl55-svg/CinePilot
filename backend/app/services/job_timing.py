"""Serialize database timestamps as UTC, including SQLite's naive datetimes."""
from datetime import UTC, datetime


def utc_timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()
