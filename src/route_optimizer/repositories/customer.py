"""CustomerRepository: queries for one ERD entity (Class Diagram 3). Short forms: see base.py."""

from __future__ import annotations

from sqlalchemy import func, select

from route_optimizer.models import (
    Customer,
    GeocodeStatus,
)
from route_optimizer.repositories.base import Repository


class CustomerRepository(Repository[Customer]):
    model = Customer

    def find_match(self, name: str, address: str) -> Customer | None:
        """Existing customer with the same name and address (avoids duplicates on import)."""
        return self.s.scalars(
            select(Customer).where(func.lower(Customer.name) == name.lower(), func.lower(Customer.address) == address.lower())
        ).first()

    def find_pending_geocode(self, limit: int = 50) -> list[Customer]:
        """Customers waiting for geocoding."""
        return list(
            self.s.scalars(select(Customer).where(Customer.geocode_status == GeocodeStatus.PENDING).order_by(Customer.id).limit(limit))
        )

    def find_unresolved(self) -> list[Customer]:
        """Customers without usable coordinates (REQ-5)."""
        return list(
            self.s.scalars(
                select(Customer).where(Customer.geocode_status != GeocodeStatus.RESOLVED).order_by(Customer.id)
            )
        )
