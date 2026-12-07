"""DFD process 2.4 - Check Feasibility (Class Diagram 2).

One FeasibilityChecker is shared by every strategy. The native heuristics
call ``is_feasible`` inside their search loops. Whatever engine produced a
plan, ``validate`` audits it independently before it is stored, so a bug in
any strategy (including a mis-modelled OR-Tools constraint) is caught rather
than dispatched (REQ-12 to REQ-15, REQ-27).

Keywords and short forms used in this file
------------------------------------------
feasible : satisfies every constraint: capacity, time windows, depot hours, shift, locks
TW       : time window - earliest and latest time service may start at a stop
capacity : maximum load (kg) a vehicle may carry on one route
shift    : maximum route duration of a vehicle, from leaving to returning to the depot
DFD      : data flow diagram; process 2.0 = route optimisation, 2.1-2.4 its sub-processes
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from route_optimizer.optimizer.constraints import ConstraintSet


@dataclass
class Violation:
    route: int | None
    node: int | None
    kind: str
    detail: str

    def __str__(self) -> str:
        """The human-readable detail."""
        return self.detail


class FeasibilityChecker:
    def __init__(self, constraints: ConstraintSet):
        """Use the given ConstraintSet for every check."""
        self.constraints = constraints

    # --- Class Diagram 2 operations (route = (nodes, vehicle)) -----------
    def check_capacity(self, nodes: Sequence[int], vehicle: int) -> bool:
        """Capacity rule only (REQ-13)."""
        c = self.constraints
        return sum(c.demand[n] for n in nodes) <= c.capacity[vehicle]

    def check_time_window(self, nodes: Sequence[int], vehicle: int) -> bool:
        """Time-window rule only (REQ-14)."""
        if self.constraints.allow_late_arrival:
            return True
        return all(st.late_by == 0 for st in self.constraints.schedule(nodes, vehicle).stops)

    def check_shift(self, nodes: Sequence[int], vehicle: int) -> bool:
        """Shift length and depot closing rule only (REQ-15)."""
        c = self.constraints
        sched = c.schedule(nodes, vehicle)
        return sched.duration <= c.max_shift[vehicle] and sched.return_depot <= c.close_s

    def is_feasible(self, nodes: Sequence[int], vehicle: int) -> bool:
        """All rules at once - the fast path used by every search move."""
        return self.constraints.is_feasible(nodes, vehicle)

    # --- full audit of a solution ----------------------------------------
    def validate(self, solution) -> list[Violation]:
        """Independent audit of a whole solution: every rule, duplicates, missing orders."""
        c = self.constraints
        req = c.req
        out: list[Violation] = []
        seen: dict[int, int] = {}
        used: set[int] = set()
        for ri, route in enumerate(solution.routes):
            if not route.nodes:
                continue
            if not 0 <= route.vehicle < len(req.vehicles):
                out.append(Violation(ri, None, "vehicle", f"unknown vehicle index {route.vehicle}"))
                continue
            if route.vehicle in used:
                out.append(Violation(ri, None, "vehicle", f"vehicle {req.vehicle_label(route.vehicle)} used twice"))
            used.add(route.vehicle)
            for n in route.nodes:
                if not 0 < n < req.n_nodes:
                    out.append(Violation(ri, n, "node", f"invalid node {n}"))
                    continue
                if n in seen:
                    out.append(Violation(ri, n, "duplicate", f"order {req.order_label(n)} visited twice"))
                seen[n] = ri
            if not c.is_feasible(route.nodes, route.vehicle):
                for msg in c.violations(route.nodes, route.vehicle) or ["route infeasible"]:
                    out.append(Violation(ri, None, "constraint", msg))
        for n in range(1, req.n_nodes):
            if n not in seen and n not in solution.unassigned:
                out.append(Violation(None, n, "missing", f"order {req.order_label(n)} neither routed nor reported unassigned"))
            if n in seen and n in solution.unassigned:
                out.append(Violation(None, n, "duplicate", f"order {req.order_label(n)} both routed and unassigned"))
        return out
