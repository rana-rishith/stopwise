"""Persistence layer (Class Diagram 3).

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

One module per repository; import them from here.
"""

from route_optimizer.repositories.base import Repository
from route_optimizer.repositories.customer import CustomerRepository
from route_optimizer.repositories.depot import DepotRepository
from route_optimizer.repositories.driver import DriverRepository
from route_optimizer.repositories.order import OrderRepository
from route_optimizer.repositories.pod import PodRepository
from route_optimizer.repositories.route import RouteRepository
from route_optimizer.repositories.route_stop import RouteStopRepository
from route_optimizer.repositories.user import UserRepository
from route_optimizer.repositories.vehicle import VehicleRepository

__all__ = [
    "Repository",
    "UserRepository",
    "DepotRepository",
    "VehicleRepository",
    "DriverRepository",
    "CustomerRepository",
    "OrderRepository",
    "RouteRepository",
    "RouteStopRepository",
    "PodRepository",
]
