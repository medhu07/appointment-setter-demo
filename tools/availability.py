"""Deterministic slot calculation; timezone aware, including DST transitions."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from tools.domain import BookingError, UTC, overlaps, stamp
from tools.check_setup import DAYS


def local_instant(day, clock, zone):
    """Return an unambiguous real local instant, or None for DST folds/gaps."""
    naive = datetime.combine(day, clock)
    first = naive.replace(tzinfo=zone, fold=0)
    second = naive.replace(tzinfo=zone, fold=1)
    if first.utcoffset() != second.utcoffset():
        return None
    if first.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != naive:
        return None
    return first.astimezone(UTC)


def service_by_id(config, service_id):
    for service in config["services"]:
        if service["id"] == service_id:
            return service
    raise BookingError("Please choose a valid service. Send START to begin again.")


def day_range(day, zone):
    # Midnight ambiguity is rare; rejecting such a date is safer than guessing.
    start = local_instant(day, time.min, zone)
    end = local_instant(day + timedelta(days=1), time.min, zone)
    if start is None or end is None:
        raise BookingError("This date has a timezone transition. Please choose another date or contact the business.")
    return start, end


def available_slots(config, service_id, day_text, busy, now):
    try:
        day = date.fromisoformat(day_text)
        if day.isoformat() != day_text:
            raise ValueError
    except (ValueError, TypeError):
        raise BookingError("Please enter the date as YYYY-MM-DD.") from None
    zone = ZoneInfo(config["timezone"])
    rules = config["booking_rules"]
    today = now.astimezone(zone).date()
    if not today <= day <= today + timedelta(days=rules["maximum_advance_days"]):
        raise BookingError(f"Choose a date between {today} and {today + timedelta(days=rules['maximum_advance_days'])}.")
    if day_text in config["closed_dates"]:
        return []
    service = service_by_id(config, service_id)
    duration = timedelta(minutes=service["duration_minutes"])
    before = timedelta(minutes=service["buffer_before_minutes"])
    after = timedelta(minutes=service["buffer_after_minutes"])
    lead = now.astimezone(UTC) + timedelta(minutes=rules["minimum_notice_minutes"])
    result = []
    for opening, closing in config["weekly_hours"][DAYS[day.weekday()]]:
        opens = local_instant(day, time.fromisoformat(opening), zone)
        closes = local_instant(day, time.fromisoformat(closing), zone)
        if opens is None or closes is None:
            continue
        cursor = datetime.combine(day, time.fromisoformat(opening))
        end_wall = datetime.combine(day, time.fromisoformat(closing))
        while cursor < end_wall:
            start = local_instant(day, cursor.time(), zone)
            if start is not None:
                end = start + duration
                reserve_start, reserve_end = start - before, end + after
                # Appointment end must also be unambiguous when displayed to customers.
                local_end = end.astimezone(zone)
                end_valid = local_instant(local_end.date(), local_end.time(), zone)
                if (end_valid == end and start >= lead and reserve_start >= opens and reserve_end <= closes
                        and not any(overlaps(reserve_start, reserve_end, a, b) for a, b in busy)):
                    result.append({"start": stamp(start), "end": stamp(end),
                                   "reserve_start": stamp(reserve_start), "reserve_end": stamp(reserve_end)})
            cursor += timedelta(minutes=rules["slot_interval_minutes"])
    return result
