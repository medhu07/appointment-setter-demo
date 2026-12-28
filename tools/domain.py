"""Shared scheduling types. All stored instants are UTC ISO-8601 strings."""
from datetime import datetime, timezone

UTC = timezone.utc


class BookingError(Exception):
    """A safe, customer-facing scheduling error."""


class ProviderError(Exception):
    """A sanitized provider failure; never contains tokens or response bodies."""


def now_utc():
    return datetime.now(UTC)


def instant(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("An explicit timezone is required")
    return parsed.astimezone(UTC)


def stamp(value):
    if value.tzinfo is None:
        raise ValueError("An explicit timezone is required")
    return value.astimezone(UTC).isoformat(timespec="seconds")


def overlaps(start, end, other_start, other_end):
    return start < other_end and end > other_start
