"""Enumerations used by the entities (role, record, order, route, stop, lock, geocode status).

Each value is stored as a short string column, so SQLite and PostgreSQL behave the same.
(Full list of short forms: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import enum


# ---------------------------------------------------------------- enumerations
class RoleType(str, enum.Enum):  # REQ-50
    ADMINISTRATOR = "ADMINISTRATOR"
    DISPATCHER = "DISPATCHER"
    OPERATIONS_MANAGER = "OPERATIONS_MANAGER"
    DRIVER = "DRIVER"


class RecordStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    UNAVAILABLE = "UNAVAILABLE"  # REQ-9: temporarily out of service
    INACTIVE = "INACTIVE"  # REQ-8, REQ-11: deactivated instead of deleted


class OrderStatus(str, enum.Enum):
    PENDING = "PENDING"  # waiting to be planned
    PLANNED = "PLANNED"  # on a draft or approved route
    DISPATCHED = "DISPATCHED"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class RouteStatus(str, enum.Enum):  # BR-1
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    DISPATCHED = "DISPATCHED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"


class StopStatus(str, enum.Enum):
    PENDING = "PENDING"
    ARRIVED = "ARRIVED"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"


class LockType(str, enum.Enum):  # REQ-26
    NONE = "NONE"
    VEHICLE = "VEHICLE"
    POSITION = "POSITION"


class GeocodeStatus(str, enum.Enum):  # REQ-4, REQ-5
    RESOLVED = "RESOLVED"
    PENDING = "PENDING"
    UNRESOLVED = "UNRESOLVED"
