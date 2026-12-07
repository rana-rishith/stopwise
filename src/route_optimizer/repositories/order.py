"""OrderRepository: queries for one ERD entity (Class Diagram 3). Short forms: see base.py."""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from route_optimizer.models import (
    Customer,
    Order,
    OrderStatus,
)
from route_optimizer.repositories.base import Repository


class OrderRepository(Repository[Order]):
    model = Order

    def _q(self):
        """Base query that eager-loads customer and stop (avoids N+1 queries)."""
        return select(Order).options(selectinload(Order.customer), selectinload(Order.route_stop))

    def find_by_reference(self, ref: str) -> Order | None:
        """Order by its stop reference."""
        return self.s.scalars(select(Order).where(Order.reference == ref)).first()

    def find_by_date(self, d: date, status: OrderStatus | None = None) -> list[Order]:
        """Orders for a date, optionally by status, by window then reference."""
        q = self._q().where(Order.order_date == d)
        if status is not None:
            q = q.where(Order.status == status)
        return list(self.s.scalars(q.order_by(Order.window_start, Order.reference)))

    def find_unassigned(self, d: date) -> list[Order]:
        """Orders for the day that are not on any route."""
        q = self._q().where(Order.order_date == d, Order.status == OrderStatus.PENDING)
        return list(self.s.scalars(q.order_by(Order.reference)))

    def search(self, d: date | None = None, status: OrderStatus | None = None, text: str = "") -> list[Order]:
        """Orders by date, status and free text (reference, recipient, address)."""
        q = self._q()
        if d is not None:
            q = q.where(Order.order_date == d)
        if status is not None:
            q = q.where(Order.status == status)
        if text:
            like = f"%{text.lower()}%"
            q = q.join(Order.customer).where(
                func.lower(Order.reference).like(like) | func.lower(Customer.name).like(like) | func.lower(Customer.address).like(like)
            )
        return list(self.s.scalars(q.order_by(Order.order_date.desc(), Order.window_start, Order.reference).limit(1000)))

    def next_reference(self) -> str:
        """Next free automatic reference ORD-00001, ORD-00002, ..."""
        n = (self.s.scalar(select(func.max(Order.id))) or 0) + 1
        ref = f"ORD-{n:05d}"
        while self.find_by_reference(ref):
            n += 1
            ref = f"ORD-{n:05d}"
        return ref
