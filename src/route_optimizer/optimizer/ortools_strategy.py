"""OrToolsStrategy - a ConstructionStrategy built on Google OR-Tools (CON-2).

The same CVRPTW as the rest of the optimiser, expressed in OR-Tools'
routing library:

* arc cost            = road distance (metres)               REQ-16
* "Capacity" dimension = per-vehicle capacity                 REQ-13
* "Time" dimension     = travel time + service time at the origin node,
                         with slack so a vehicle may wait     REQ-14
* node time windows    = CumulVar(order) in [start, end]      REQ-14
* depot hours          = start/end cumul in [open, close]     REQ-15
* shift length         = span upper bound per vehicle         REQ-15
* vehicle locks        = VehicleVar(order) in {-1, v}         REQ-26
* position locks       = "Stops" counting dimension, CumulVar fixed
* disjunctions         = an order may be dropped at a large penalty, so an
                         over-constrained day still returns a plan with
                         the dropped orders listed            REQ-19

First solution: SAVINGS. Improvement: GUIDED_LOCAL_SEARCH until the time
budget runs out (REQ-18) or the user cancels (REQ-21). A warm start from
the current draft is used when one is given.

Only the visiting sequences are taken from OR-Tools. Timings and
feasibility are recomputed by the project's own ConstraintSet, so every
engine reports ETAs the same way and is audited by the same checker.

Keywords and short forms used in this file
------------------------------------------
OR-Tools         : Google's open-source operations-research library; its routing solver is one
                   engine
GLS              : guided local search - OR-Tools metaheuristic that penalises frequently used arcs
                   to escape local optima
disjunction      : OR-Tools construct letting a node be dropped for a penalty (used for unassigned
                   orders)
dimension        : OR-Tools cumulative quantity along a route (Capacity, Time, Stops)
cumul / CumulVar : value of a dimension when a vehicle reaches a node (e.g. arrival time)
span             : OR-Tools: end cumul minus start cumul of a route (here, route duration)
savings          : Clarke-Wright savings heuristic: s(i,j) = d(i,0) + d(0,j) - d(i,j), merge routes
                   with the biggest saving first
lock             : dispatcher's pin of a stop to a vehicle or to a position, honoured on re-
                   optimisation (REQ-26)
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import math

from route_optimizer.optimizer.context import SearchContext
from route_optimizer.optimizer.request import OptimizationRequest
from route_optimizer.optimizer.solution import Solution, SolutionRoute

DROP_PENALTY = 10_000_000  # metres-equivalent cost of leaving one order unserved
PRIORITY_STEP = 10_000  # extra penalty per priority level; << DROP_PENALTY, so it only breaks ties


class OrToolsStrategy:
    name = "ortools"

    def __init__(self) -> None:
        """Remember the solver status and how many solutions it found."""
        self.status: int | None = None
        self.solutions_found = 0

    def build(self, req: OptimizationRequest, ctx: SearchContext) -> Solution:
        """Build the OR-Tools routing model, solve it and read back the routes."""
        from ortools.constraint_solver import pywrapcp, routing_enums_pb2

        c = ctx.checker.constraints
        n_veh = len(req.vehicles)
        if n_veh == 0:
            return Solution(unassigned={n: "No vehicles available" for n in range(1, req.n_nodes)})
        if req.n_nodes == 1:
            return Solution(routes=[SolutionRoute(v, []) for v in range(n_veh)])

        # The index manager translates our node numbers <-> OR-Tools' internal
        # indices (each vehicle gets its own start/end copies of the depot).
        manager = pywrapcp.RoutingIndexManager(req.n_nodes, n_veh, 0)  # 0 = depot node
        routing = pywrapcp.RoutingModel(manager)
        dist, ttime = ctx.matrix.distance, ctx.matrix.travel_time
        service, demand = c.service, c.demand

        def distance_cb(i, j):
            """Arc cost callback: distance between two OR-Tools indices."""
            return dist[manager.IndexToNode(i)][manager.IndexToNode(j)]

        def time_cb(i, j):
            """Time callback: service time at the origin + travel time."""
            a, b = manager.IndexToNode(i), manager.IndexToNode(j)
            return ttime[a][b] + service[a]

        dist_idx = routing.RegisterTransitCallback(distance_cb)
        routing.SetArcCostEvaluatorOfAllVehicles(dist_idx)
        # REQ-16: distance first, vehicle count second. A fixed cost of 1 metre
        # per used vehicle only breaks ties between equally short plans.
        routing.SetFixedCostOfAllVehicles(1)

        demand_idx = routing.RegisterUnaryTransitCallback(lambda i: demand[manager.IndexToNode(i)])
        routing.AddDimensionWithVehicleCapacity(demand_idx, 0, c.capacity, True, "Capacity")

        # Time dimension: AddDimension(callback, slack_max, capacity, fix_start_cumul_to_zero, name)
        #  slack_max = horizon -> a vehicle may wait as long as needed for a window
        #  capacity  = horizon -> no time value can exceed depot closing time
        #  False     -> vehicles need not start at time 0 (they start at opening)
        horizon = c.close_s
        time_idx = routing.RegisterTransitCallback(time_cb)
        routing.AddDimension(time_idx, horizon, horizon, False, "Time")
        tdim = routing.GetDimensionOrDie("Time")

        for node in range(1, req.n_nodes):
            idx = manager.NodeToIndex(node)
            prio = max(0, req.orders[node - 1].priority)
            # Disjunction: the solver may skip this order, paying a huge penalty,
            # so it only drops orders that really cannot be served (REQ-19).
            # Higher priority -> slightly higher penalty -> dropped last among
            # otherwise equal choices. Serving more orders always wins first.
            routing.AddDisjunction([idx], DROP_PENALTY + PRIORITY_STEP * prio)
            start, end = c.tw[node]
            end = min(end, horizon)
            if start > end:
                routing.ActiveVar(idx).SetValue(0)
                continue
            tdim.CumulVar(idx).SetRange(start, end)
            lv = c.lock_vehicle[node]
            if lv is not None:
                # VehicleVar = which vehicle visits this node; -1 means "dropped".
                routing.VehicleVar(idx).SetValues([-1, lv])

        for v in range(n_veh):
            tdim.CumulVar(routing.Start(v)).SetRange(c.open_s, c.close_s)
            tdim.CumulVar(routing.End(v)).SetRange(c.open_s, c.close_s)
            # Span = end time - start time of the route = route duration (shift, REQ-15).
            tdim.SetSpanUpperBoundForVehicle(c.max_shift[v], v)
            routing.AddVariableMaximizedByFinalizer(tdim.CumulVar(routing.Start(v)))
            routing.AddVariableMinimizedByFinalizer(tdim.CumulVar(routing.End(v)))

        if any(p is not None for p in c.lock_position):
            # "Stops" dimension counts visits: +1 per node, so its cumul at an
            # order equals that order's 1-based position on the route.
            count_idx = routing.RegisterUnaryTransitCallback(lambda i: 1)
            routing.AddDimension(count_idx, 0, req.n_nodes + 1, True, "Stops")
            sdim = routing.GetDimensionOrDie("Stops")
            for node in range(1, req.n_nodes):
                lp = c.lock_position[node]
                if lp is not None:
                    sdim.CumulVar(manager.NodeToIndex(node)).SetRange(lp, lp)

        def on_solution():
            """Called on every improved solution: report progress, honour cancel."""
            self.solutions_found += 1
            ctx.report("construct", strategy=self.name, solutions=self.solutions_found,
                       objective=routing.CostVar().Max())
            if ctx.cancel.cancelled:
                routing.solver().FinishCurrentSearch()

        routing.AddAtSolutionCallback(on_solution)
        # Cancel also works before the first solution is found (REQ-21).
        routing.AddSearchMonitor(routing.solver().CustomLimit(lambda: ctx.cancel.cancelled))

        params = pywrapcp.DefaultRoutingSearchParameters()
        params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.SAVINGS
        params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
        params.time_limit.FromMilliseconds(max(1000, int(math.floor(ctx.remaining() * 1000))))

        assignment = None
        if req.initial_routes:
            warm = [
                [manager.NodeToIndex(req.node_of(o)) for o in req.initial_routes.get(v.id, []) if _has(req, o)]
                for v in req.vehicles
            ]
            routing.CloseModelWithParameters(params)
            initial = routing.ReadAssignmentFromRoutes(warm, True)
            if initial is not None:
                assignment = routing.SolveFromAssignmentWithParameters(initial, params)
        if assignment is None:
            assignment = routing.SolveWithParameters(params)
        self.status = int(routing.status())

        if assignment is None:
            if ctx.cancel.cancelled:
                return Solution(routes=[SolutionRoute(v, []) for v in range(n_veh)],
                                unassigned={n: "Cancelled" for n in range(1, req.n_nodes)})
            # No first solution within the budget (very large or very tight
            # instance): fall back to the fast savings construction.
            from route_optimizer.optimizer.construction import SavingsHeuristic

            ctx.report("construct", strategy="savings (OR-Tools fallback)")
            return SavingsHeuristic().build(req, ctx)

        # Read each vehicle's chain Start -> Next -> ... -> End back into node lists.
        routes: list[SolutionRoute] = []
        visited: set[int] = set()
        for v in range(n_veh):
            nodes: list[int] = []
            index = assignment.Value(routing.NextVar(routing.Start(v)))
            while not routing.IsEnd(index):
                node = manager.IndexToNode(index)
                nodes.append(node)
                visited.add(node)
                index = assignment.Value(routing.NextVar(index))
            routes.append(SolutionRoute(v, nodes))
        if not visited and not ctx.cancel.cancelled and any(ctx.checker.is_feasible([n], v) for n in range(1, req.n_nodes) for v in range(n_veh)):
            # OR-Tools stopped with every order dropped (time ran out before a
            # real first solution): use the fast savings construction instead.
            from route_optimizer.optimizer.construction import SavingsHeuristic

            ctx.report("construct", strategy="savings (OR-Tools fallback)")
            return SavingsHeuristic().build(req, ctx)
        unassigned = {n: c.unplaced_reason(n) for n in range(1, req.n_nodes) if n not in visited}
        return Solution(routes=routes, unassigned=unassigned)


def _has(req: OptimizationRequest, order_id: str) -> bool:
    """True when the order id is part of this request."""
    try:
        req.node_of(order_id)
        return True
    except KeyError:
        return False
