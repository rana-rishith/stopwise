"""ERD entity VEHICLE (Class Diagram 1).

Relationships name other entities as strings or type hints only; SQLAlchemy
resolves them once every entity module is imported (see models/__init__.py).
(Short forms: GLOSSARY.md at the repository root and models/base.py.)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import (
    Float,
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from route_optimizer.models.base import Base, _enum
from route_optimizer.models.enums import RecordStatus

if TYPE_CHECKING:  # type hints only; avoids circular imports
    from route_optimizer.models.depot import Depot


class Vehicle(Base):
    __tablename__ = "vehicle"
    id: Mapped[int] = mapped_column("vehicle_id", primary_key=True)
    depot_id: Mapped[int] = mapped_column(ForeignKey("depot.depot_id"))
    reg_number: Mapped[str] = mapped_column(String(32), unique=True)
    capacity: Mapped[float] = mapped_column(Float)
    vehicle_type: Mapped[str] = mapped_column(String(64), default="Van")
    max_shift_duration: Mapped[int] = mapped_column(Integer, default=540)  # minutes
    status: Mapped[RecordStatus] = mapped_column(_enum(RecordStatus), default=RecordStatus.ACTIVE)

    depot: Mapped[Depot] = relationship(back_populates="vehicles")

    def is_available(self) -> bool:
        """True when the vehicle may be planned (status ACTIVE)."""
        return self.status == RecordStatus.ACTIVE

    def can_carry(self, load: float) -> bool:
        """True when the load fits the vehicle's capacity."""
        return load <= self.capacity
