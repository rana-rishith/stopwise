"""ERD entity ORDER (Class Diagram 1).

Relationships name other entities as strings or type hints only; SQLAlchemy
resolves them once every entity module is imported (see models/__init__.py).
(Short forms: GLOSSARY.md at the repository root and models/base.py.)
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import TYPE_CHECKING

from sqlalchemy import (
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from route_optimizer.models.base import Base, _enum, utcnow
from route_optimizer.models.enums import OrderStatus

if TYPE_CHECKING:  # type hints only; avoids circular imports
    from route_optimizer.models.customer import Customer
    from route_optimizer.models.route_stop import RouteStop


class Order(Base):
    __tablename__ = "order"
    id: Mapped[int] = mapped_column("order_id", primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customer.customer_id"))
    reference: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # REQ-1 stop reference
    order_date: Mapped[date] = mapped_column(Date, index=True)  # planned delivery date
    demand: Mapped[float] = mapped_column(Float)
    window_start: Mapped[time] = mapped_column(Time)
    window_end: Mapped[time] = mapped_column(Time)
    service_duration: Mapped[int] = mapped_column(Integer, default=10)  # minutes
    priority: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[OrderStatus] = mapped_column(_enum(OrderStatus), default=OrderStatus.PENDING, index=True)
    notes: Mapped[str] = mapped_column(Text, default="")  # REQ-30
    unassigned_reason: Mapped[str] = mapped_column(String(255), default="")  # REQ-19
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    customer: Mapped[Customer] = relationship(back_populates="orders")
    route_stop: Mapped[RouteStop | None] = relationship(back_populates="order", uselist=False)

    def is_feasible_at(self, t: time) -> bool:
        """True when service may start at time t (inside the time window)."""
        return self.window_start <= t <= self.window_end

    def get_time_window(self) -> tuple[time, time]:
        """(window_start, window_end)."""
        return self.window_start, self.window_end

    @property
    def is_editable(self) -> bool:
        """REQ-6: no changes once its plan has been dispatched."""
        return self.status in (OrderStatus.PENDING, OrderStatus.PLANNED, OrderStatus.CANCELLED)
