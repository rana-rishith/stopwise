"""Shared column helpers for the entity modules.

Units
-----
capacity, demand                      kilograms (float)
service_duration, max_shift_duration  minutes (int)
total_distance                        kilometres (float)
total_duration                        minutes (int)
open/close times, time windows, ETAs  wall-clock ``time`` in the configured
                                      time zone (BR-10)
actual timestamps                     timezone-aware ``datetime``, stored UTC

Attributes beyond the ERD (each needed by a numbered SRS requirement) are
marked with the requirement in a comment.

Keywords and short forms used in this file
------------------------------------------
ORM            : object-relational mapper (SQLAlchemy) - Python classes mapped to tables
ERD            : entity-relationship diagram (the nine persistent entities)
PK / FK        : primary key / foreign key
TW             : time window - earliest and latest time service may start at a stop
ETA            : estimated time of arrival
POD            : proof of delivery - recipient name, signature, photos, GPS position
GPS            : Global Positioning System - here, the phone's latitude/longitude
lock           : dispatcher's pin of a stop to a vehicle or to a position, honoured on re-
                 optimisation (REQ-26)
UTC            : Coordinated Universal Time; all timestamps are stored in UTC
naive datetime : datetime without a time zone; treated as UTC here
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from datetime import datetime, time, timezone

from sqlalchemy import Enum

from route_optimizer.core.db import Base

__all__ = ["Base", "utcnow", "time_to_s", "s_to_time", "_enum"]


def utcnow() -> datetime:
    """Current time as a timezone-aware UTC (Coordinated Universal Time) datetime."""
    return datetime.now(timezone.utc)


def time_to_s(t: time | None) -> int:
    """time(9, 30) -> 34200 seconds since midnight (the optimiser's unit)."""
    return 0 if t is None else t.hour * 3600 + t.minute * 60 + t.second


def s_to_time(seconds: int) -> time:
    """34200 -> time(9, 30); clamped to the same day."""
    seconds = max(0, min(int(seconds), 24 * 3600 - 1))
    return time(seconds // 3600, (seconds % 3600) // 60, seconds % 60)


def _enum(cls):
    """Store a Python Enum as a short string column (portable across SQLite/PostgreSQL)."""
    return Enum(cls, native_enum=False, length=24)
