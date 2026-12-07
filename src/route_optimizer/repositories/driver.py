"""DriverRepository: queries for one ERD entity (Class Diagram 3). Short forms: see base.py."""

from __future__ import annotations

from sqlalchemy import func, select

from route_optimizer.models import (
    Driver,
    RecordStatus,
    Route,
)
from route_optimizer.repositories.base import Repository


class DriverRepository(Repository[Driver]):
    model = Driver

    def find_available(self) -> list[Driver]:
        """Active drivers, by name."""
        return list(self.s.scalars(select(Driver).where(Driver.status == RecordStatus.ACTIVE).order_by(Driver.name)))

    def find_by_user(self, user_id: int) -> Driver | None:
        """Driver record linked to a sign-in account."""
        return self.s.scalars(select(Driver).where(Driver.user_id == user_id)).first()

    def is_referenced(self, driver_id: int) -> bool:
        """True when any route uses the driver (REQ-11)."""
        return self.s.scalar(select(func.count()).select_from(Route).where(Route.driver_id == driver_id)) > 0
