"""DepotRepository: queries for one domain entity. Short forms: see base.py."""

from __future__ import annotations

from sqlalchemy import select

from route_optimizer.models import (
    Depot,
)
from route_optimizer.repositories.base import Repository


class DepotRepository(Repository[Depot]):
    model = Depot

    def find_default(self) -> Depot | None:
        """The single depot."""
        return self.s.scalars(select(Depot).order_by(Depot.id).limit(1)).first()
