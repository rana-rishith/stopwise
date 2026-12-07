"""RouteStopRepository: queries for one ERD entity (Class Diagram 3). Short forms: see base.py."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from route_optimizer.models import (
    Order,
    RouteStop,
)
from route_optimizer.repositories.base import Repository


class RouteStopRepository(Repository[RouteStop]):
    model = RouteStop

    def find_full(self, id_: int) -> RouteStop | None:
        """A stop with its order, customer, route and POD."""
        q = select(RouteStop).options(
            selectinload(RouteStop.order).selectinload(Order.customer),
            selectinload(RouteStop.route),
            selectinload(RouteStop.pod),
        )
        return self.s.scalars(q.where(RouteStop.id == id_)).first()
