"""RouteRepository: queries for one ERD entity (Class Diagram 3). Short forms: see base.py."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from route_optimizer.models import (
    Order,
    Route,
    RouteStatus,
    RouteStop,
)
from route_optimizer.repositories.base import Repository


class RouteRepository(Repository[Route]):
    model = Route

    def _q(self):
        """Base query eager-loading stops, orders, customers, POD, vehicle and driver."""
        return select(Route).options(
            selectinload(Route.stops).selectinload(RouteStop.order).selectinload(Order.customer),
            selectinload(Route.stops).selectinload(RouteStop.pod),
            selectinload(Route.vehicle),
            selectinload(Route.driver),
        )

    def find_full(self, id_: int) -> Route | None:
        """One route with everything the pages need."""
        return self.s.scalars(self._q().where(Route.id == id_)).first()

    def find_by_date(self, d: date, status: RouteStatus | None = None) -> list[Route]:
        """All routes of a plan date, optionally by status."""
        q = self._q().where(Route.route_date == d)
        if status is not None:
            q = q.where(Route.status == status)
        return list(self.s.scalars(q.order_by(Route.vehicle_id)))

    def find_in_range(self, start: date, end: date) -> list[Route]:
        """Non-draft routes between two dates (reports)."""
        q = self._q().where(Route.route_date >= start, Route.route_date <= end, Route.status != RouteStatus.DRAFT)
        return list(self.s.scalars(q.order_by(Route.route_date, Route.vehicle_id)))

    def find_for_driver(self, driver_id: int, d: date | None = None) -> list[Route]:
        """A driver's dispatched/in-progress/completed routes."""
        q = self._q().where(
            Route.driver_id == driver_id,
            Route.status.in_([RouteStatus.DISPATCHED, RouteStatus.IN_PROGRESS, RouteStatus.COMPLETED]),
        )
        if d is not None:
            q = q.where(Route.route_date == d)
        return list(self.s.scalars(q.order_by(Route.route_date.desc(), Route.id)))

    def save_with_stops(self, r: Route) -> Route:
        """Persist a route; its stops cascade with it."""
        self.s.add(r)
        self.s.flush()
        return r

    def plan_dates(self, limit: int = 30) -> list[date]:
        """Most recent dates that have a plan."""
        q = select(Route.route_date).distinct().order_by(Route.route_date.desc()).limit(limit)
        return list(self.s.scalars(q))
