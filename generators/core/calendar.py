"""US calendar shared by the domains: Eastern time with DST, federal holidays, business days."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

UTC = timezone.utc
EASTERN = ZoneInfo("America/New_York")


def local_midnight_utc(day: date) -> datetime:
    """Start of a local (New York) day, in UTC."""
    return datetime.combine(day, time(0), tzinfo=EASTERN).astimezone(UTC)


def local_day_length(day: date) -> timedelta:
    """23 h on the spring-forward Sunday, 25 h on the fall-back Sunday, 24 h otherwise."""
    return local_midnight_utc(day + timedelta(days=1)) - local_midnight_utc(day)


def local_to_utc(local: datetime) -> datetime:
    """Naive New York wall-clock time -> aware UTC. A non-existent time (spring gap) moves forward."""
    return local.replace(tzinfo=EASTERN).astimezone(UTC)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """n-th given weekday (0 = Monday) of a month; n = -1 means the last one."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7, weeks=n - 1)
    last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


@lru_cache(maxsize=None)
def federal_holidays(year: int) -> frozenset[date]:
    """Federal Reserve holidays: banks are closed, nothing settles."""
    fixed = [
        date(year, 1, 1),
        date(year, 6, 19),
        date(year, 7, 4),
        date(year, 11, 11),
        date(year, 12, 25),
    ]
    floating = [
        _nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),  # Presidents' Day
        _nth_weekday(year, 5, 0, -1),  # Memorial Day
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 10, 0, 2),  # Columbus Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
    ]
    # The Fed does not move Saturday holidays to Friday - only Sunday ones to Monday.
    return frozenset(
        [d + timedelta(days=1) if d.weekday() == 6 else d for d in fixed] + floating
    )


def is_business_day(day: date) -> bool:
    return day.weekday() < 5 and day not in federal_holidays(day.year)


def next_business_day(day: date) -> date:
    """The first business day on or after `day`."""
    while not is_business_day(day):
        day += timedelta(days=1)
    return day


def previous_business_day(day: date) -> date:
    """The last business day strictly before `day`."""
    day -= timedelta(days=1)
    while not is_business_day(day):
        day -= timedelta(days=1)
    return day


NEW_ENGLAND_STATES = ("MA", "CT", "RI", "NH", "ME", "VT")
