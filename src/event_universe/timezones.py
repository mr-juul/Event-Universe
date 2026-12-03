from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]
    ZoneInfoNotFoundError = Exception  # type: ignore[assignment,misc]

# Windows Python has no IANA database unless the tzdata package is installed. These zones
# follow the EU rule (CET/CEST, switch at 01:00 UTC on the last Sundays of March and October).
EU_CENTRAL_ZONES = frozenset({
    "Europe/Copenhagen", "Europe/Berlin", "Europe/Oslo", "Europe/Stockholm", "Europe/Amsterdam",
    "Europe/Brussels", "Europe/Paris", "Europe/Vienna", "Europe/Prague", "Europe/Warsaw",
})


class TimezoneError(ValueError):
    pass


def _last_sunday(year: int, month: int) -> date:
    following = date(year + (month == 12), month % 12 + 1, 1)
    last = following - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def _eu_offset(local: datetime) -> timedelta:
    year = local.year
    start = datetime.combine(_last_sunday(year, 3), time(2, 0))   # 01:00 UTC = 02:00 CET
    end = datetime.combine(_last_sunday(year, 10), time(3, 0))    # 01:00 UTC = 03:00 CEST
    if start <= local < end:
        return timedelta(hours=2)
    return timedelta(hours=1)


def localize(local: datetime, zone: str) -> datetime:
    """Attach the zone's UTC offset to a naive local time."""
    if local.tzinfo is not None:
        raise TimezoneError("expected a naive local datetime")
    if ZoneInfo is not None:
        try:
            return local.replace(tzinfo=ZoneInfo(zone))
        except (ZoneInfoNotFoundError, ValueError):
            pass
    if zone in EU_CENTRAL_ZONES:
        return local.replace(tzinfo=timezone(_eu_offset(local)))
    raise TimezoneError(f"time zone {zone!r} is unavailable; install the tzdata package")
