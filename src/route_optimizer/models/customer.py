"""ERD entity CUSTOMER (Class Diagram 1).

Relationships name other entities as strings or type hints only; SQLAlchemy
resolves them once every entity module is imported (see models/__init__.py).
(Short forms: GLOSSARY.md at the repository root and models/base.py.)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import (
    Float,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from route_optimizer.models.base import Base, _enum
from route_optimizer.models.enums import GeocodeStatus, OrderStatus

if TYPE_CHECKING:  # type hints only; avoids circular imports
    from route_optimizer.models.order import Order


class Customer(Base):
    __tablename__ = "customer"
    id: Mapped[int] = mapped_column("customer_id", primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(255), default="")
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    phone: Mapped[str] = mapped_column(String(32), default="")
    geocode_status: Mapped[GeocodeStatus] = mapped_column(_enum(GeocodeStatus), default=GeocodeStatus.RESOLVED)  # REQ-4
    geocode_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)  # REQ-4

    orders: Mapped[list[Order]] = relationship(back_populates="customer")

    def get_location(self) -> tuple[float, float] | None:
        """(latitude, longitude), or None while the address is unresolved."""
        if self.latitude is None or self.longitude is None:
            return None
        return self.latitude, self.longitude

    def get_open_orders(self) -> list[Order]:
        """Orders not yet finished (pending, planned or dispatched)."""
        return [o for o in self.orders if o.status in (OrderStatus.PENDING, OrderStatus.PLANNED, OrderStatus.DISPATCHED)]

    @property
    def is_resolved(self) -> bool:
        """True when geocoding succeeded and coordinates exist (REQ-5)."""
        return self.geocode_status == GeocodeStatus.RESOLVED and self.get_location() is not None
