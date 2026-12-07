"""DFD process 2.2 - Construct Initial Routes (Class Diagram 2).

``InitialRouteConstructor`` delegates to a ``ConstructionStrategy``
(Strategy pattern). Two strategies realise the interface:

* ``SavingsHeuristic``  - parallel Clarke-Wright savings (Clarke & Wright,
  1964), extended for time windows, a mixed fleet and stop locks.
* ``OrToolsStrategy``   - Google OR-Tools: SAVINGS first solution, then
  guided local search (see ortools_strategy.py).

Savings heuristic, step by step
-------------------------------
1. Orders locked to a vehicle (REQ-26) seed that vehicle's route.
2. Every other order starts on its own route: depot -> i -> depot.
3. For each ordered pair (i, j) the saving of driving i -> j instead of
   returning to the depot in between is
        s(i, j) = d(i, 0) + d(0, j) - d(i, j)
4. Walk the savings from largest to smallest; join the route ending in i
   to the route starting with j when the joined route is feasible on the
   largest vehicle (capacity, windows, depot hours, shift).
5. Give each joined route a real vehicle, heaviest route first, choosing
   the smallest vehicle that can still run it (best fit).
6. Routes left without a vehicle are dissolved and their orders are put
   back by cheapest feasible insertion; orders that still fit nowhere are
   returned as unassigned with the reason (REQ-19).

Keywords and short forms used in this file
------------------------------------------
savings          : Clarke-Wright savings heuristic: s(i,j) = d(i,0) + d(0,j) - d(i,j), merge routes
                   with the biggest saving first
node             : a point in the matrix; 0 = depot, k = the k-th order of the request
feasible         : satisfies every constraint: capacity, time windows, depot hours, shift, locks
lock             : dispatcher's pin of a stop to a vehicle or to a position, honoured on re-
                   optimisation (REQ-26)
strategy pattern : interchangeable algorithms behind one interface (construction/improvement
                   strategies)
DFD              : data flow diagram; process 2.0 = route optimisation, 2.1-2.4 its sub-processes
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from typing import Protocol

from route_optimizer.optimizer.context import SearchContext
from route_optimizer.optimizer.insertion import insert_all
from route_optimizer.optimizer.request import OptimizationRequest
from route_optimizer.optimizer.solution import Solution, SolutionRoute


class ConstructionStrategy(Protocol):
    name: str

    def build(self, req: OptimizationRequest, ctx: SearchContext) -> Solution:
        """Build a complete first solution for the request."""
        ...


class SavingsHeuristic:
    name = "savings"

    def __init__(self) -> None:
        """Keep the last savings list for inspection (useful in the viva demo)."""
        self.last_savings: list[tuple[int, int, int]] = []

    def compute_savings(self, nodes: list[int], ctx: SearchContext) -> list[tuple[int, int, int]]:
        """``(saving, i, j)`` for every ordered pair, largest first."""
        d = ctx.matrix.distance
        out = []
        for i in nodes:
            di0 = d[i][0]
            for j in nodes:
                if i != j:
                    s = di0 + d[0][j] - d[i][j]
                    if s > 0:
                        out.append((s, i, j))
        out.sort(key=lambda x: (-x[0], x[1], x[2]))
        self.last_savings = out
        return out

    @staticmethod
    def _position_seed(fixed: list[int], v: int, free: list[int], ctx: SearchContext) -> tuple[list[int] | None, set[int]]:
        """Seed route for vehicle v that puts each position-locked order at its
        exact position, filling gaps with the nearest free orders that keep the
        partial route feasible. Returns (None, set()) when that is impossible."""
        c = ctx.checker.constraints
        d = ctx.matrix.distance
        by_pos = {c.lock_position[n]: n for n in fixed}
        if len(by_pos) != len(fixed):
            return None, set()  # two orders locked to the same position
        seq: list[int] = []
        used: set[int] = set()
        for pos in range(1, max(by_pos) + 1):
            if pos in by_pos:
                seq.append(by_pos[pos])
                continue
            last = seq[-1] if seq else 0
            # nearest free orders first; try a few until one keeps the prefix feasible
            for n in sorted((n for n in free if n not in used), key=lambda n: (d[last][n], n))[:40]:
                if ctx.checker.is_feasible(seq + [n], v):
                    seq.append(n)
                    used.add(n)
                    break
            else:
                return None, set()
        if not ctx.checker.is_feasible(seq, v):
            return None, set()
        return seq, used

    def build(self, req: OptimizationRequest, ctx: SearchContext) -> Solution:
        """Clarke-Wright savings with locks, time windows and a mixed fleet (steps 1-6 above)."""
        checker = ctx.checker
        c = checker.constraints
        n_veh = len(req.vehicles)
        if n_veh == 0:
            return Solution(unassigned={n: "No vehicles available" for n in range(1, req.n_nodes)})

        # "big" = the largest vehicle. Merges are tested against it first, because
        # a route that does not fit the largest vehicle fits no vehicle.
        big = max(range(n_veh), key=lambda v: (req.vehicles[v].capacity, req.vehicles[v].max_shift_s, -v))
        unassigned: dict[int, str] = {}

        # 1. locked seeds
        seeds: dict[int, list[int]] = {}
        free_nodes: list[int] = []
        for n in range(1, req.n_nodes):
            lv = c.lock_vehicle[n]
            if lv is None:
                free_nodes.append(n)
            else:
                seeds.setdefault(lv, []).append(n)
        seed_pool: list[int] = []
        warm: set[int] = set()
        for v, nodes in seeds.items():
            # Warm start from the current draft route when it is still valid,
            # so position locks begin satisfied.
            prev = [req.node_of(o) for o in req.initial_routes.get(req.vehicles[v].id, []) if _known(req, o)]
            if prev and set(nodes) <= set(prev) and checker.is_feasible(prev, v):
                seeds[v] = prev
                warm.update(prev)
                continue
            fixed = sorted((n for n in nodes if c.lock_position[n] is not None), key=lambda n: c.lock_position[n])
            seed_pool.extend(n for n in nodes if c.lock_position[n] is None)
            if not fixed:
                seeds[v] = []
                continue
            # Exact positions: fill any gap (e.g. locks at 1 and 3) with nearby
            # free orders, then check the seed. If it cannot be made feasible,
            # those locked orders are reported unassigned instead of producing
            # a plan the audit would reject.
            seed, used = self._position_seed(fixed, v, [n for n in free_nodes if n not in warm], ctx)
            if seed is None:
                seeds[v] = []
                for n in fixed:
                    unassigned[n] = c.unplaced_reason(n)
            else:
                seeds[v] = seed
                warm.update(used)
        free_nodes = [n for n in free_nodes if n not in warm]

        # 2. singletons
        route_of: dict[int, int] = {}
        routes: dict[int, list[int]] = {}
        for n in free_nodes:
            if checker.is_feasible([n], big):
                routes[n] = [n]
                route_of[n] = n
            else:
                fits = [v for v in range(n_veh) if checker.is_feasible([n], v)]
                if fits:  # e.g. only a smaller vehicle with a longer shift fits
                    seed_pool.append(n)
                else:
                    unassigned[n] = c.singleton_reason(n)

        # 3-4. merge by savings
        # route_of[n] = id of the route that currently contains n;
        # routes[id]  = that route's node list.
        for _, i, j in self.compute_savings(sorted(routes), ctx):
            ra, rb = route_of[i], route_of[j]
            if ra == rb:
                continue  # already on the same route
            A, B = routes[ra], routes[rb]
            # i must END route A and j must START route B, so that joining them
            # replaces the trips i->depot and depot->j with the single arc i->j.
            if A[-1] != i or B[0] != j:
                continue
            cand = A + B
            if not checker.is_feasible(cand, big):
                continue
            routes[ra] = cand
            del routes[rb]
            for n in B:
                route_of[n] = ra

        # 5. assign vehicles (seeded vehicles are taken)
        plans: list[SolutionRoute] = [SolutionRoute(v, list(nodes)) for v, nodes in seeds.items() if nodes]
        free = set(range(n_veh)) - {v for v, s in seeds.items() if s}
        pool = list(seed_pool)
        merged = sorted(routes.values(), key=lambda r: (-sum(c.demand[n] for n in r), r[0]))
        for seq in merged:
            fits = [v for v in free if checker.is_feasible(seq, v)]
            if not fits:
                pool.extend(seq)
                continue
            v = min(fits, key=lambda v: (req.vehicles[v].capacity, req.vehicles[v].max_shift_s, v))
            free.discard(v)
            plans.append(SolutionRoute(v, list(seq)))
        for v in sorted(free):
            plans.append(SolutionRoute(v, []))

        # 6. repair
        for n in insert_all(pool, plans, ctx.matrix, checker):
            unassigned[n] = c.unplaced_reason(n)

        plans.sort(key=lambda r: r.vehicle)
        return Solution(routes=plans, unassigned=unassigned)


def _known(req: OptimizationRequest, order_id: str) -> bool:
    """True when the order id is part of this request."""
    try:
        req.node_of(order_id)
        return True
    except KeyError:
        return False


class InitialRouteConstructor:
    def __init__(self, strategy: ConstructionStrategy):
        """Hold the chosen ConstructionStrategy."""
        self.strategy = strategy

    def set_strategy(self, strategy: ConstructionStrategy) -> None:
        """Swap the construction strategy (Strategy pattern)."""
        self.strategy = strategy

    def construct(self, req: OptimizationRequest, ctx: SearchContext) -> Solution:
        """DFD 2.2: run the strategy and report progress."""
        ctx.report("construct", strategy=self.strategy.name)
        return self.strategy.build(req, ctx)
