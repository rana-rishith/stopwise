"""PodRepository: queries for one ERD entity (Class Diagram 3). Short forms: see base.py."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from route_optimizer.models import (
    ProofOfDelivery,
    Route,
    RouteStop,
)
from route_optimizer.repositories.base import Repository


class PodRepository(Repository[ProofOfDelivery]):
    model = ProofOfDelivery

    def find_by_stop(self, stop_id: int) -> ProofOfDelivery | None:
        """POD of a stop, if captured."""
        return self.s.scalars(select(ProofOfDelivery).where(ProofOfDelivery.route_stop_id == stop_id)).first()

    def find_older_than(self, cutoff: date) -> list[ProofOfDelivery]:
        """POD records from routes before a date (retention, BR-8)."""
        q = (
            select(ProofOfDelivery)
            .join(RouteStop, ProofOfDelivery.route_stop_id == RouteStop.id)
            .join(Route, RouteStop.route_id == Route.id)
            .where(Route.route_date < cutoff)
        )
        return list(self.s.scalars(q))
