"""Domain model - the nine ERD entities, with the operations of Class Diagram 1.

One module per entity:
    user.py                  USER
    depot.py                 DEPOT
    vehicle.py               VEHICLE
    driver.py                DRIVER
    customer.py              CUSTOMER
    order.py                 ORDER
    route.py                 ROUTE
    route_stop.py            ROUTE_STOP
    proof_of_delivery.py     PROOF_OF_DELIVERY
    enums.py                 status and role enumerations
    base.py                  Base class and time helpers

Import from here (``from route_optimizer.models import Order``): importing this
package registers every entity with SQLAlchemy, so relationships resolve.

Units
-----
capacity, demand                      kilograms (float)
service_duration, max_shift_duration  minutes (int)
total_distance                        kilometres (float)
total_duration                        minutes (int)
open/close times, time windows, ETAs  wall-clock ``time`` in the configured
                                      time zone (BR-10)
actual timestamps                     timezone-aware ``datetime``, stored UTC

Attributes beyond the ERD (each needed by a numbered SRS requirement) are
marked with the requirement in a comment.
"""

from route_optimizer.models.base import Base, _enum, s_to_time, time_to_s, utcnow
from route_optimizer.models.customer import Customer
from route_optimizer.models.depot import Depot
from route_optimizer.models.driver import Driver
from route_optimizer.models.enums import GeocodeStatus, LockType, OrderStatus, RecordStatus, RoleType, RouteStatus, StopStatus
from route_optimizer.models.order import Order
from route_optimizer.models.proof_of_delivery import ProofOfDelivery
from route_optimizer.models.route import Route
from route_optimizer.models.route_stop import RouteStop
from route_optimizer.models.user import User
from route_optimizer.models.vehicle import Vehicle

__all__ = [
    "Base",
    "_enum",
    "s_to_time",
    "time_to_s",
    "utcnow",
    "RoleType",
    "RecordStatus",
    "OrderStatus",
    "RouteStatus",
    "StopStatus",
    "LockType",
    "GeocodeStatus",
    "User",
    "Depot",
    "Vehicle",
    "Driver",
    "Customer",
    "Order",
    "Route",
    "RouteStop",
    "ProofOfDelivery",
]
