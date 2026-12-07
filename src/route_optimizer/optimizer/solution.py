"""Solution (Class Diagram 2): the routes and unassigned orders of one run.

Keywords and short forms used in this file
------------------------------------------
node  : a point in the matrix; 0 = depot, k = the k-th order of the request
depot : node 0; every route starts and ends there
ETA   : estimated time of arrival
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from dataclasses import dataclass, field

from route_optimizer.optimizer.constraints import RouteSchedule

UNASSIGNED_PENALTY = 10_000_000  # metres-equivalent per unserved order


@dataclass
class SolutionRoute:
    vehicle: int  # index into OptimizationRequest.vehicles
    nodes: list[int] = field(default_factory=list)  # depot implicit at both ends


@dataclass
class PlannedRoute:
    """A route ready to be persisted as Route + RouteStop rows."""

    vehicle_id: str
    order_ids: list[str]
    schedule: RouteSchedule


@dataclass
class Solution:
    routes: list[SolutionRoute] = field(default_factory=list)
    unassigned: dict[int, str] = field(default_factory=dict)  # node -> reason
    total_distance: int = 0
    total_duration: int = 0
    objective_value: float = 0.0

    # --- Class Diagram 2 operations -------------------------------------
    def add_route(self, route: SolutionRoute) -> None:
        """Append a route."""
        self.routes.append(route)

    def evaluate(self, constraints) -> float:
        """Recompute totals. Objective (REQ-16): fewest unassigned orders,
        then least distance, then fewest vehicles."""
        dist = dur = 0
        for r in self.routes:
            if r.nodes:
                sched = constraints.schedule(r.nodes, r.vehicle)
                dist += sched.distance
                dur += sched.duration
        self.total_distance, self.total_duration = dist, dur
        self.objective_value = UNASSIGNED_PENALTY * len(self.unassigned) + dist + 0.001 * self.vehicles_used
        return self.objective_value

    def to_route_plan(self, constraints) -> list[PlannedRoute]:
        """Routes with their schedules, ready to persist as Route/RouteStop rows."""
        req = constraints.req
        plan = []
        for r in self.routes:
            if not r.nodes:
                continue
            plan.append(
                PlannedRoute(
                    vehicle_id=req.vehicles[r.vehicle].id,
                    order_ids=[req.order_id(n) for n in r.nodes],
                    schedule=constraints.schedule(r.nodes, r.vehicle),
                )
            )
        return plan

    # --- helpers ---------------------------------------------------------
    @property
    def vehicles_used(self) -> int:
        """Number of non-empty routes."""
        return sum(1 for r in self.routes if r.nodes)

    def key(self, matrix) -> tuple[int, int, int]:
        """Comparison key (unassigned, distance, vehicles): smaller is better (REQ-16)."""
        return (len(self.unassigned), sum(matrix.route_distance(r.nodes) for r in self.routes), self.vehicles_used)

    def copy(self) -> Solution:
        """Deep enough copy to modify routes without touching the original."""
        return Solution(
            routes=[SolutionRoute(r.vehicle, list(r.nodes)) for r in self.routes],
            unassigned=dict(self.unassigned),
            total_distance=self.total_distance,
            total_duration=self.total_duration,
            objective_value=self.objective_value,
        )
