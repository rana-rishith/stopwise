"""ERD entity ROUTE_STOP (Class Diagram 1).

Relationships name other entities as strings or type hints only; SQLAlchemy
resolves them once every entity module is imported (see models/__init__.py).
(Short forms: GLOSSARY.md at the repository root and models/base.py.)
"""

from __future__ import annotations

from datetime import datetime, time
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Time,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from route_optimizer.models.base import Base, _enum, time_to_s, utcnow
from route_optimizer.models.enums import LockType, OrderStatus, StopStatus

if TYPE_CHECKING:  # type hints only; avoids circular imports
    from route_optimizer.models.order import Order
    from route_optimizer.models.proof_of_delivery import ProofOfDelivery
    from route_optimizer.models.route import Route
    from route_optimizer.models.user import User


class RouteStop(Base):
    __tablename__ = "route_stop"
    id: Mapped[int] = mapped_column("route_stop_id", primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("route.route_id", ondelete="CASCADE"))
    order_id: Mapped[int] = mapped_column(ForeignKey("order.order_id"), unique=True)  # Order 1 -- 0..1 RouteStop
    sequence_no: Mapped[int] = mapped_column(Integer)
    est_arrival_time: Mapped[time] = mapped_column(Time)
    act_arrival_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[StopStatus] = mapped_column(_enum(StopStatus), default=StopStatus.PENDING)
    # REQ-23 schedule detail, REQ-43/44 live ETA, REQ-26 lock, REQ-32/33 outcome record
    est_service_start: Mapped[time] = mapped_column(Time)
    est_departure_time: Mapped[time] = mapped_column(Time)
    wait_minutes: Mapped[int] = mapped_column(Integer, default=0)
    distance_from_prev: Mapped[float] = mapped_column(Float, default=0.0)  # km
    load_after: Mapped[float] = mapped_column(Float, default=0.0)
    eta: Mapped[time] = mapped_column(Time)
    lock: Mapped[LockType] = mapped_column(_enum(LockType), default=LockType.NONE)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason: Mapped[str] = mapped_column(String(255), default="")
    updated_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("user.user_id"), nullable=True)
    position_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    position_lng: Mapped[float | None] = mapped_column(Float, nullable=True)

    route: Mapped[Route] = relationship(back_populates="stops")
    order: Mapped[Order] = relationship(back_populates="route_stop")
    pod: Mapped[ProofOfDelivery | None] = relationship(back_populates="route_stop", uselist=False, cascade="all, delete-orphan")
    updated_by: Mapped[User | None] = relationship()

    def mark_arrived(self, t: datetime) -> None:
        """Record arrival at time t."""
        self.status = StopStatus.ARRIVED
        self.act_arrival_time = t

    def mark_delivered(self, t: datetime | None = None) -> None:
        """Record a delivery (and its arrival time if not already recorded)."""
        t = t or utcnow()
        if self.act_arrival_time is None:
            self.act_arrival_time = t
        self.status = StopStatus.DELIVERED
        self.completed_at = t
        self.order.status = OrderStatus.DELIVERED

    def get_delay(self, now_s: int | None = None) -> int:
        """Minutes the live ETA is past the end of the time window (0 if on time)."""
        eta_s = time_to_s(self.eta)
        if now_s is not None and self.is_open:
            eta_s = max(eta_s, now_s)
        return max(0, (eta_s - time_to_s(self.order.window_end)) // 60)

    def is_late(self, now_s: int | None = None) -> bool:
        """REQ-44: at risk when the expected arrival is after the window."""
        return self.is_open and self.get_delay(now_s) > 0

    @property
    def is_open(self) -> bool:
        """True while the stop is pending or arrived (not yet completed)."""
        return self.status in (StopStatus.PENDING, StopStatus.ARRIVED)
