"""VehicleRepository: queries for one ERD entity (Class Diagram 3). Short forms: see base.py."""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select

from route_optimizer.models import (
    RecordStatus,
    Route,
    RouteStatus,
    Vehicle,
)
from route_optimizer.repositories.base import Repository


class VehicleRepository(Repository[Vehicle]):
    model = Vehicle

    def find_available(self, d: date | None = None) -> list[Vehicle]:
        """Active vehicles, minus any already on a non-draft route that day."""
        q = select(Vehicle).where(Vehicle.status == RecordStatus.ACTIVE)
        if d is not None:
            busy = select(Route.vehicle_id).where(Route.route_date == d, Route.status != RouteStatus.DRAFT)
            q = q.where(Vehicle.id.not_in(busy))
        return list(self.s.scalars(q.order_by(Vehicle.id)))

    def is_referenced(self, vehicle_id: int) -> bool:
        """True when any route uses the vehicle (REQ-11)."""
        return self.s.scalar(select(func.count()).select_from(Route).where(Route.vehicle_id == vehicle_id)) > 0
