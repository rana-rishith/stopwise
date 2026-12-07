"""ERD entity DRIVER (Class Diagram 1).

Relationships name other entities as strings or type hints only; SQLAlchemy
resolves them once every entity module is imported (see models/__init__.py).
(Short forms: GLOSSARY.md at the repository root and models/base.py.)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import (
    ForeignKey,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from route_optimizer.models.base import Base, _enum
from route_optimizer.models.enums import RecordStatus, RouteStatus

if TYPE_CHECKING:  # type hints only; avoids circular imports
    from route_optimizer.models.route import Route
    from route_optimizer.models.user import User


class Driver(Base):
    __tablename__ = "driver"
    id: Mapped[int] = mapped_column("driver_id", primary_key=True)
    # REQ-53: link to the sign-in account so a driver sees only their routes.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.user_id"), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    license_no: Mapped[str] = mapped_column(String(32), default="")
    contact_number: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[RecordStatus] = mapped_column(_enum(RecordStatus), default=RecordStatus.ACTIVE)

    user: Mapped[User | None] = relationship(back_populates="driver")
    routes: Mapped[list[Route]] = relationship(back_populates="driver")

    def is_available(self) -> bool:
        """True when the driver may be assigned (status ACTIVE)."""
        return self.status == RecordStatus.ACTIVE

    def get_active_route(self) -> Route | None:
        """The earliest dispatched or in-progress route of this driver, if any."""
        live = [r for r in self.routes if r.status in (RouteStatus.DISPATCHED, RouteStatus.IN_PROGRESS)]
        return min(live, key=lambda r: r.route_date) if live else None
