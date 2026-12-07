"""Generic Repository[T] (Class Diagram 3): add, get, list, delete for one entity type.

Persistence layer (Class Diagram 3).

Every repository realises the generic ``Repository[T]`` interface, so the
service layer depends on an abstraction rather than on SQL. Repositories
are the only classes that build queries.

Keywords and short forms used in this file
------------------------------------------
repository     : class that owns all queries for one entity (Repository pattern)
ORM            : object-relational mapper (SQLAlchemy) - Python classes mapped to tables
eager loading  : load related rows in the same query (selectinload) to avoid N+1 queries
N+1 query      : one query for a list, then one more per item - slow; avoided with eager loading
flush / commit : flush sends pending SQL; commit makes it permanent
PK / FK        : primary key / foreign key
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from typing import Generic, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from route_optimizer.core.db import Base

T = TypeVar("T", bound=Base)


class Repository(Generic[T]):
    model: type[T]

    def __init__(self, session: Session):
        """Bind the repository to a session."""
        self.s = session

    def find_by_id(self, id_: int) -> T | None:
        """Row by primary key (PK), or None."""
        return self.s.get(self.model, id_)

    def find_all(self) -> list[T]:
        """Every row, ordered by id."""
        return list(self.s.scalars(select(self.model).order_by(self.model.id)))

    def save(self, e: T) -> T:
        """Add (or re-add) an entity and flush so it gets an id."""
        self.s.add(e)
        self.s.flush()
        return e

    def delete(self, id_: int) -> None:
        """Delete by id if it exists."""
        obj = self.find_by_id(id_)
        if obj is not None:
            self.s.delete(obj)
            self.s.flush()
