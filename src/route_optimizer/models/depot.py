"""ERD entity DEPOT (Class Diagram 1).

Relationships name other entities as strings or type hints only; SQLAlchemy
resolves them once every entity module is imported (see models/__init__.py).
(Short forms: GLOSSARY.md at the repository root and models/base.py.)
"""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING

from sqlalchemy import (
    Float,
    String,
    Time,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from route_optimizer.models.base import Base

if TYPE_CHECKING:  # type hints only; avoids circular imports
    from route_optimizer.models.vehicle import Vehicle


class Depot(Base):
    __tablename__ = "depot"
    id: Mapped[int] = mapped_column("depot_id", primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(255), default="")
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    open_time: Mapped[time] = mapped_column(Time, default=time(7, 0))
    close_time: Mapped[time] = mapped_column(Time, default=time(20, 0))

    vehicles: Mapped[list[Vehicle]] = relationship(back_populates="depot")

    def get_location(self) -> tuple[float, float]:
        """(latitude, longitude) of the depot."""
        return self.latitude, self.longitude

    def is_open_at(self, t: time) -> bool:
        """True when the depot is open at the given wall-clock time."""
        return self.open_time <= t <= self.close_time
