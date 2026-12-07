"""ERD entity ROUTE (Class Diagram 1).

Relationships name other entities as strings or type hints only; SQLAlchemy
resolves them once every entity module is imported (see models/__init__.py).
(Short forms: GLOSSARY.md at the repository root and models/base.py.)
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from route_optimizer.models.base import Base, _enum, utcnow
from route_optimizer.models.enums import OrderStatus, RouteStatus, StopStatus

if TYPE_CHECKING:  # type hints only; avoids circular imports
    from route_optimizer.models.driver import Driver
    from route_optimizer.models.route_stop import RouteStop
    from route_optimizer.models.user import User
    from route_optimizer.models.vehicle import Vehicle


class Route(Base):
    __tablename__ = "route"
    id: Mapped[int] = mapped_column("route_id", primary_key=True)
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicle.vehicle_id"))
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("driver.driver_id"), nullable=True)
    planned_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("user.user_id"), nullable=True)
    route_date: Mapped[date] = mapped_column(Date, index=True)
    total_distance: Mapped[float] = mapped_column(Float, default=0.0)  # km
    total_duration: Mapped[int] = mapped_column(Integer, default=0)  # minutes
    status: Mapped[RouteStatus] = mapped_column(_enum(RouteStatus), default=RouteStatus.DRAFT, index=True)
    # REQ-20 plan metrics, REQ-17 estimate flag, REQ-27 approval record
    total_load: Mapped[float] = mapped_column(Float, default=0.0)
    depart_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    return_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    eta_return: Mapped[time | None] = mapped_column(Time, nullable=True)  # REQ-43
    engine: Mapped[str] = mapped_column(String(16), default="")
    solver_runtime_s: Mapped[float] = mapped_column(Float, default=0.0)
    travel_estimated: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("user.user_id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    vehicle: Mapped[Vehicle] = relationship()
    driver: Mapped[Driver | None] = relationship(back_populates="routes")
    planned_by: Mapped[User | None] = relationship(foreign_keys=[planned_by_user_id])
    approved_by: Mapped[User | None] = relationship(foreign_keys=[approved_by_user_id])
    stops: Mapped[list[RouteStop]] = relationship(
        back_populates="route", order_by="RouteStop.sequence_no", cascade="all, delete-orphan"
    )

    # BR-4: one route per vehicle per date
    __table_args__ = (UniqueConstraint("route_date", "vehicle_id", name="uq_route_vehicle_date"),)

    @property
    def code(self) -> str:
        """Readable route code, e.g. R261012-RJ14-GA-1001 (date + vehicle)."""
        return f"R{self.route_date:%y%m%d}-{self.vehicle.reg_number}"

    def add_stop(self, s: RouteStop) -> None:
        """Append a stop at the end, numbering it."""
        s.sequence_no = len(self.stops) + 1
        self.stops.append(s)

    def remove_stop(self, seq: int) -> RouteStop:
        """Remove the stop with a given sequence number and renumber the rest."""
        stop = next(s for s in self.stops if s.sequence_no == seq)
        self.stops.remove(stop)
        self.resequence()
        return stop

    def resequence(self) -> None:
        """Renumber stops 1..n in their current order."""
        for i, s in enumerate(sorted(self.stops, key=lambda s: s.sequence_no), start=1):
            s.sequence_no = i

    def compute_totals(self) -> None:
        """Recompute the total load from the stops."""
        self.total_load = round(sum(s.order.demand for s in self.stops), 2)

    def get_load(self) -> float:
        """Sum of the demands on this route."""
        return sum(s.order.demand for s in self.stops)

    def dispatch(self) -> None:
        """Mark the route and its orders as dispatched."""
        self.status = RouteStatus.DISPATCHED
        self.dispatched_at = utcnow()
        for s in self.stops:
            s.order.status = OrderStatus.DISPATCHED

    def counts(self) -> dict[str, int]:
        """Delivered / failed / remaining stop counts (REQ-43)."""
        out = {"delivered": 0, "failed": 0, "remaining": 0}
        for s in self.stops:
            if s.status == StopStatus.DELIVERED:
                out["delivered"] += 1
            elif s.status == StopStatus.FAILED:
                out["failed"] += 1
            else:
                out["remaining"] += 1
        return out
