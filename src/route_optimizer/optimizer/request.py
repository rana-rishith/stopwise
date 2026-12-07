"""OptimizationRequest and its value objects (Class Diagram 2).

The optimiser is a standalone module (SRS OTH-8): it never imports the web
application or the database. The service layer converts stored Depot,
Order and Vehicle entities into these plain snapshots.

Conventions used everywhere in the optimiser:

* Node ``0`` is the depot; node ``k`` (k >= 1) is ``orders[k - 1]``.
* Times are integer seconds since midnight of the planning day.
* Distances are integer metres.
* A time window constrains the *start of service* (SRS REQ-14): a vehicle
  that arrives early waits; arriving after ``window_end`` is infeasible.
* A vehicle may leave the depot at any time after opening. Its route
  duration (leave depot to return) must not exceed ``max_shift_s``
  (REQ-15), and it must be back before the depot closes.

Keywords and short forms used in this file
------------------------------------------
CVRPTW : Capacitated Vehicle Routing Problem with Time Windows - the planning problem this system
         solves
node   : a point in the matrix; 0 = depot, k = the k-th order of the request
TW     : time window - earliest and latest time service may start at a stop
lock   : dispatcher's pin of a stop to a vehicle or to a position, honoured on re-optimisation
         (REQ-26)
DTO    : data transfer object - plain data passed between layers (e.g. OrderInput)
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class GeoPoint:
    lat: float
    lng: float


@dataclass(frozen=True)
class DepotInfo:
    id: str
    location: GeoPoint
    open_s: int
    close_s: int


@dataclass(frozen=True)
class OrderInfo:
    id: str
    location: GeoPoint
    demand: int
    service_s: int
    window_start: int
    window_end: int
    priority: int = 0
    # REQ-26 locks, honoured on re-optimisation (REQ-21)
    locked_vehicle: str | None = None
    locked_position: int | None = None  # 1-based sequence number
    label: str = ""  # shown in messages (e.g. the stop reference)


@dataclass(frozen=True)
class VehicleInfo:
    id: str
    capacity: int
    max_shift_s: int
    label: str = ""  # shown in messages (e.g. the registration)


@dataclass
class OptimizationRequest:
    depot: DepotInfo
    orders: list[OrderInfo]
    vehicles: list[VehicleInfo]
    plan_date: date | None = None
    time_limit_sec: int = 60
    request_id: str | None = None
    # Current draft routes (vehicle id -> order ids). Used as a warm start
    # when re-optimising with locks, so position locks start satisfied.
    initial_routes: dict[str, list[str]] = field(default_factory=dict)
    _vehicle_index: dict[str, int] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        """Index vehicles by id for fast lookups."""
        self._vehicle_index = {v.id: i for i, v in enumerate(self.vehicles)}

    # --- Class Diagram 2 operations -------------------------------------
    def validate(self) -> list[str]:
        """Return a list of input errors (empty when the request is valid)."""
        errors: list[str] = []
        if self.depot.close_s <= self.depot.open_s:
            errors.append("depot closing time must be after opening time")
        if not self.vehicles:
            errors.append("at least one vehicle is required")
        ids = [o.id for o in self.orders]
        if len(ids) != len(set(ids)):
            errors.append("order ids must be unique")
        for v in self.vehicles:
            if v.capacity <= 0:
                errors.append(f"vehicle {v.id}: capacity must be positive")
            if v.max_shift_s <= 0:
                errors.append(f"vehicle {v.id}: shift length must be positive")
        for o in self.orders:
            if o.demand < 0:
                errors.append(f"order {o.id}: demand must not be negative")
            if o.service_s < 0:
                errors.append(f"order {o.id}: service duration must not be negative")
            if o.window_end < o.window_start:
                errors.append(f"order {o.id}: window end before window start")
            if o.locked_vehicle is not None and o.locked_vehicle not in self._vehicle_index:
                errors.append(f"order {o.id}: locked to unknown vehicle {o.locked_vehicle}")
            if o.locked_position is not None and o.locked_vehicle is None:
                errors.append(f"order {o.id}: a position lock needs a vehicle lock")
        if not 1 <= self.time_limit_sec <= 3600:
            errors.append("time limit must be between 1 and 3600 seconds")
        return errors

    def get_stop_count(self) -> int:
        """Number of orders (stops) to plan."""
        return len(self.orders)

    # --- node helpers used by the algorithms ----------------------------
    @property
    def n_nodes(self) -> int:
        """Orders + 1 (the depot)."""
        return len(self.orders) + 1

    def points(self) -> list[GeoPoint]:
        """Coordinates of every node, depot first."""
        return [self.depot.location] + [o.location for o in self.orders]

    def demand(self, node: int) -> int:
        """Demand at a node (0 at the depot)."""
        return 0 if node == 0 else self.orders[node - 1].demand

    def service(self, node: int) -> int:
        """Service seconds at a node (0 at the depot)."""
        return 0 if node == 0 else self.orders[node - 1].service_s

    def window(self, node: int) -> tuple[int, int]:
        """(start, end) seconds of a node; the depot's opening hours for node 0."""
        if node == 0:
            return self.depot.open_s, self.depot.close_s
        o = self.orders[node - 1]
        return o.window_start, o.window_end

    def node_of(self, order_id: str) -> int:
        """Node number of an order id."""
        if not hasattr(self, "_node_index"):
            self._node_index = {o.id: k + 1 for k, o in enumerate(self.orders)}
        return self._node_index[order_id]

    def order_id(self, node: int) -> str:
        """Order id of a node."""
        return self.orders[node - 1].id

    def order_label(self, node: int) -> str:
        """Label shown in messages (the stop reference when given)."""
        o = self.orders[node - 1]
        return o.label or o.id

    def vehicle_label(self, v: int) -> str:
        """Label shown in messages (the registration when given)."""
        return self.vehicles[v].label or self.vehicles[v].id

    def vehicle_index(self, vehicle_id: str) -> int:
        """Index of a vehicle id."""
        return self._vehicle_index[vehicle_id]

    def locked_vehicle_index(self, node: int) -> int | None:
        """Vehicle index an order is locked to, or None."""
        lv = self.orders[node - 1].locked_vehicle
        return None if lv is None else self._vehicle_index[lv]

    def locked_position(self, node: int) -> int | None:
        """Sequence number an order is locked to, or None."""
        return self.orders[node - 1].locked_position


@dataclass
class SolverConfig:
    """How the RouteOptimizer facade should run.

    ``construction`` picks the ConstructionStrategy: ``"ortools"`` (Google
    OR-Tools savings + guided local search, the default, SRS CON-2) or
    ``"savings"`` (the project's own Clarke-Wright implementation).
    ``improvement`` lists ImprovementStrategy names applied afterwards.
    """

    construction: str = "ortools"
    improvement: list[str] = field(default_factory=lambda: ["2-opt", "relocate", "exchange", "ruin-recreate"])
    time_limit_s: float = 60.0
    seed: int = 42
    max_iterations: int = 100_000
    allow_late_arrival: bool = False

    @classmethod
    def for_engine(cls, engine: str, time_limit_s: float, **kw) -> SolverConfig:
        """Preset used by the application: one name per engine."""
        if engine == "ortools":
            return cls(construction="ortools", improvement=["2-opt", "relocate"], time_limit_s=time_limit_s, **kw)
        if engine == "native":
            return cls(construction="savings", time_limit_s=time_limit_s, **kw)
        raise ValueError(f"unknown engine {engine!r}; use 'ortools' or 'native'")


ENGINES = ("ortools", "native")
