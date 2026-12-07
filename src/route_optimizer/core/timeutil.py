"""Clock helpers. All times shown to users are in one configured zone (BR-10).

Keywords and short forms used in this file
------------------------------------------
UTC            : Coordinated Universal Time; all timestamps are stored in UTC
IST            : India Standard Time (UTC+05:30), the default display zone (Asia/Kolkata)
naive datetime : datetime without a time zone; treated as UTC here
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo


def parse_hhmm(value: str) -> time:
    """'09:30' -> time(9, 30). Accepts H:MM, HH:MM and HH:MM:SS."""
    value = (value or "").strip()
    parts = value.split(":")
    if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
        raise ValueError(f"time must look like HH:MM, got {value!r}")
    h, m = int(parts[0]), int(parts[1])
    s = int(parts[2]) if len(parts) == 3 else 0
    if not (0 <= h <= 23 and 0 <= m < 60 and 0 <= s < 60):
        raise ValueError(f"invalid time {value!r}")
    return time(h, m, s)


def hhmm(t: time | None) -> str:
    """time -> 'HH:MM' ('--:--' for None)."""
    return "--:--" if t is None else t.strftime("%H:%M")


def now_utc() -> datetime:
    """Current time in UTC."""
    return datetime.now(timezone.utc)


def local(dt: datetime | None, tz: str) -> datetime | None:
    """Convert a datetime to the configured zone (naive values are treated as UTC)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ZoneInfo(tz))


def seconds_of_day(dt: datetime, tz: str) -> int:
    """Seconds since local midnight."""
    t = local(dt, tz)
    return t.hour * 3600 + t.minute * 60 + t.second


def today(tz: str) -> date:
    """Today's date in the configured zone."""
    return datetime.now(ZoneInfo(tz)).date()


def parse_date(value: str | None, default: date) -> date:
    """'YYYY-MM-DD' -> date, or the default when blank."""
    if not value:
        return default
    return date.fromisoformat(value)


def fmt_km(km: float | None) -> str:
    """12.345 -> '12.3 km'."""
    return f"{(km or 0):.1f} km"


def fmt_minutes(minutes: int | None) -> str:
    """125 -> '2 h 05 min'."""
    m = int(minutes or 0)
    h, mm = divmod(m, 60)
    return f"{h} h {mm:02d} min" if h else f"{mm} min"
