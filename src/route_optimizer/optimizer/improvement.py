"""DFD process 2.3 - Improve Routes (Class Diagram 2).

``RouteImprover`` applies a list of ``ImprovementStrategy`` objects.
Each strategy makes first-improvement moves, and every move is checked by
the shared FeasibilityChecker, so locks, capacity, windows, depot hours and
shift limits always hold.

Strategies
----------
* ``TwoOptStrategy`` (intra-route): reverse the segment between positions
  i and k. Removes self-crossings.
* ``RelocateStrategy`` (intra- and inter-route): move one order to a new
  position, possibly on another vehicle. Also empties lightly used
  routes, which lowers the vehicle count (REQ-16, secondary objective).
* ``ExchangeStrategy`` (inter-route): swap two orders between vehicles.
* ``RuinRecreateStrategy``: uses the remaining time budget to escape local
  optima. Remove a cluster of nearby orders, re-insert them by cheapest
  insertion, run the local strategies again and keep the result only if
  it is better ("iterated local search"; Shaw, 1998 for related removal).

``RouteImprover`` runs the local strategies in turn (variable
neighbourhood descent) until none improves, then any perturbation
strategy until the time budget expires (REQ-18) or the run is cancelled
(REQ-21). Every accepted local move strictly lowers total distance, so the
descent always terminates.

Keywords and short forms used in this file
------------------------------------------
2-opt             : local-search move that reverses a segment of one route to remove crossings
relocate          : local-search move that moves one stop to another position or vehicle
exchange          : local-search move that swaps two stops between vehicles
VND               : variable neighbourhood descent - apply several move types in turn until none
                    improves
ILS               : iterated local search - perturb the best solution, re-optimise, keep it if
                    better
ruin-and-recreate : remove a cluster of stops and re-insert them (the perturbation used by ILS here)
first improvement : apply the first improving move found instead of searching for the best one
strategy pattern  : interchangeable algorithms behind one interface (construction/improvement
                    strategies)
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import random
from typing import Protocol

from route_optimizer.optimizer.context import SearchContext
from route_optimizer.optimizer.insertion import insert_all
from route_optimizer.optimizer.solution import Solution


class ImprovementStrategy(Protocol):
    name: str
    perturbation: bool

    def apply(self, s: Solution, ctx: SearchContext) -> Solution:
        """Improve the solution in place and return it."""
        ...

    def get_name(self) -> str:
        """Short name, e.g. '2-opt'."""
        ...


class _Base:
    name = "base"
    perturbation = False

    def __init__(self) -> None:
        """Start the move counter at zero."""
        self.moves = 0

    def get_name(self) -> str:
        """Short name, e.g. '2-opt'."""
        return self.name


class TwoOptStrategy(_Base):
    name = "2-opt"

    def apply(self, s: Solution, ctx: SearchContext) -> Solution:
        """Reverse route segments while that shortens a route and stays feasible."""
        m, checker = ctx.matrix, ctx.checker
        for route in s.routes:
            improved = True
            while improved and not ctx.should_stop():
                improved = False
                seq = route.nodes
                n = len(seq)
                if n < 2:
                    break
                current = m.route_distance(seq)
                for i in range(n - 1):
                    for k in range(i + 1, n):
                        # Reverse positions i..k:  a b [c d e] f  ->  a b [e d c] f
                        # Full route distance is recomputed (correct even when
                        # the matrix is asymmetric, e.g. one-way streets in OSRM).
                        cand = seq[:i] + seq[i:k + 1][::-1] + seq[k + 1:]
                        if m.route_distance(cand) - current < 0 and checker.is_feasible(cand, route.vehicle):
                            route.nodes = cand
                            self.moves += 1
                            improved = True
                            break
                    if improved:
                        break
        return s


class RelocateStrategy(_Base):
    name = "relocate"

    def apply(self, s: Solution, ctx: SearchContext) -> Solution:
        """Move single orders to cheaper positions/vehicles while feasible."""
        d, checker = ctx.matrix.distance, ctx.checker
        improved = True
        while improved and not ctx.should_stop():
            improved = False
            routes = s.routes
            for a, ra in enumerate(routes):
                for p in range(len(ra.nodes)):
                    node = ra.nodes[p]
                    prev = ra.nodes[p - 1] if p > 0 else 0
                    nxt = ra.nodes[p + 1] if p + 1 < len(ra.nodes) else 0
                    # Distance saved by taking `node` out:  prev->node->nxt  becomes  prev->nxt
                    gain = d[prev][node] + d[node][nxt] - d[prev][nxt]
                    if gain <= 0:
                        continue  # removing it saves nothing, so no move can help
                    removed = ra.nodes[:p] + ra.nodes[p + 1:]
                    for b, rb in enumerate(routes):
                        target = removed if a == b else rb.nodes
                        for q in range(len(target) + 1):
                            if a == b and q == p:
                                continue
                            tp = target[q - 1] if q > 0 else 0
                            tn = target[q] if q < len(target) else 0
                            # Cost of inserting between tp and tn, minus what removal saved.
                            # Only a strictly negative total is an improvement.
                            if d[tp][node] + d[node][tn] - d[tp][tn] - gain >= 0:
                                continue
                            new_target = target[:q] + [node] + target[q:]
                            if a == b:
                                ok = checker.is_feasible(new_target, ra.vehicle)
                            else:
                                ok = checker.is_feasible(new_target, rb.vehicle) and checker.is_feasible(
                                    removed, ra.vehicle
                                )
                            if ok:
                                if a == b:
                                    ra.nodes = new_target
                                else:
                                    rb.nodes, ra.nodes = new_target, removed
                                self.moves += 1
                                improved = True
                                break
                        if improved:
                            break
                    if improved:
                        break
                if improved:
                    break
        return s


class ExchangeStrategy(_Base):
    name = "exchange"

    def apply(self, s: Solution, ctx: SearchContext) -> Solution:
        """Swap pairs of orders between vehicles while that shortens the total."""
        d, checker = ctx.matrix.distance, ctx.checker
        improved = True
        while improved and not ctx.should_stop():
            improved = False
            routes = s.routes
            for a in range(len(routes)):
                A = routes[a].nodes
                for b in range(a + 1, len(routes)):
                    B = routes[b].nodes
                    for p, x in enumerate(A):
                        ap = A[p - 1] if p > 0 else 0
                        an = A[p + 1] if p + 1 < len(A) else 0
                        for q, y in enumerate(B):
                            bp = B[q - 1] if q > 0 else 0
                            bn = B[q + 1] if q + 1 < len(B) else 0
                            # Change in distance when x (route A) and y (route B) swap:
                            # new arcs around y in A and x in B, minus the old arcs.
                            delta = (
                                d[ap][y] + d[y][an] - d[ap][x] - d[x][an]
                                + d[bp][x] + d[x][bn] - d[bp][y] - d[y][bn]
                            )
                            if delta >= 0:
                                continue
                            newA = A[:p] + [y] + A[p + 1:]
                            newB = B[:q] + [x] + B[q + 1:]
                            if checker.is_feasible(newA, routes[a].vehicle) and checker.is_feasible(
                                newB, routes[b].vehicle
                            ):
                                routes[a].nodes, routes[b].nodes = newA, newB
                                self.moves += 1
                                improved = True
                                break
                        if improved:
                            break
                    if improved:
                        break
                if improved:
                    break
        return s


class RuinRecreateStrategy(_Base):
    name = "ruin-recreate"
    perturbation = True

    def __init__(self, local: list[ImprovementStrategy], frac: float = 0.15, min_remove: int = 2):
        """frac = share of orders removed per round; local = strategies used to repair."""
        super().__init__()
        self.local = local
        self.frac = frac
        self.min_remove = min_remove
        self.rounds = 0
        self.accepted = 0

    def apply(self, s: Solution, ctx: SearchContext) -> Solution:
        """Ruin-and-recreate rounds until time runs out; keep only improvements."""
        rng = random.Random(ctx.seed)
        m, checker = ctx.matrix, ctx.checker
        c = checker.constraints
        best = s.copy()
        best_key = best.key(m)
        while not ctx.should_stop():
            # Free orders on routes without position locks may be removed; taking
            # stops off a position-locked route would shift the locked positions.
            movable = [
                n
                for r in best.routes
                if not any(c.lock_position[x] is not None for x in r.nodes)
                for n in r.nodes
                if c.lock_vehicle[n] is None
            ]
            if len(movable) < 2:
                break
            self.rounds += 1
            # RUIN: pick a random stop and remove it with its k-1 nearest
            # neighbours ("related removal" - nearby stops are the ones that can
            # usefully trade places between routes).
            k = min(len(movable), max(self.min_remove, int(len(movable) * self.frac * rng.uniform(0.5, 1.0))))
            seed_node = rng.choice(movable)
            removed = sorted(movable, key=lambda n: (m.distance[seed_node][n], n))[:k]
            gone = set(removed)
            cand = best.copy()
            for r in cand.routes:
                r.nodes = [n for n in r.nodes if n not in gone]
            # RECREATE: put the removed stops (and any unassigned ones) back by
            # cheapest feasible insertion, then polish with the local moves.
            reasons = dict(cand.unassigned)
            pool = removed + sorted(reasons)
            cand.unassigned = {}
            for n in insert_all(pool, cand.routes, m, checker, ctx.deadline):
                cand.unassigned[n] = reasons.get(n) or c.unplaced_reason(n)
            for strat in self.local:
                strat.apply(cand, ctx)
            # ACCEPT only if every route is still feasible and the result is
            # better: fewer unassigned, then shorter, then fewer vehicles.
            if not all(checker.is_feasible(r.nodes, r.vehicle) for r in cand.routes):
                continue
            key = cand.key(m)
            if key < best_key:
                best, best_key = cand, key
                self.accepted += 1
                self.moves += 1
                ctx.report("improve", strategy=self.name, distance=key[1], unassigned=key[0])
        s.routes, s.unassigned = best.routes, best.unassigned
        return s


class RouteImprover:
    def __init__(self, strategies: list[ImprovementStrategy], max_iterations: int = 100_000):
        """Hold the improvement strategies and an iteration cap."""
        self.strategies = strategies
        self.max_iterations = max_iterations
        self.iterations = 0

    @staticmethod
    def accept(delta: float) -> bool:
        """Local search acceptance rule: strictly better only."""
        return delta < 0

    def improve(self, s: Solution, ctx: SearchContext) -> Solution:
        """DFD 2.3: VND (variable neighbourhood descent), re-insert leftovers, then perturbation."""
        local = [x for x in self.strategies if not x.perturbation]
        perturb = [x for x in self.strategies if x.perturbation]
        while self.iterations < self.max_iterations and not ctx.should_stop():
            self.iterations += 1
            before = s.key(ctx.matrix)
            for strat in local:
                if ctx.should_stop():
                    break
                strat.apply(s, ctx)
            after = s.key(ctx.matrix)
            ctx.report("improve", strategy="local search", distance=after[1], unassigned=after[0])
            if not self.accept(after[1] - before[1]) and after[0] == before[0]:
                break
        # Freed capacity may now fit orders that were left out.
        if s.unassigned and not ctx.cancel.cancelled:
            reasons = dict(s.unassigned)
            left = set(insert_all(sorted(reasons), s.routes, ctx.matrix, ctx.checker, ctx.deadline + 1.0))
            s.unassigned = {n: r for n, r in reasons.items() if n in left}
        for strat in perturb:
            strat.apply(s, ctx)
        return s

    def stats(self) -> dict:
        """Move counts per strategy, for the run report."""
        out = {"iterations": self.iterations, "moves": {x.name: x.moves for x in self.strategies}}
        for x in self.strategies:
            if isinstance(x, RuinRecreateStrategy):
                out["ruin_recreate"] = {"rounds": x.rounds, "accepted": x.accepted}
        return out


def make_strategies(names: list[str]) -> list[ImprovementStrategy]:
    """Turn names like ['2-opt', 'relocate'] into strategy objects."""
    registry = {"2-opt": TwoOptStrategy, "relocate": RelocateStrategy, "exchange": ExchangeStrategy}
    local = [registry[n]() for n in names if n in registry]
    unknown = [n for n in names if n not in registry and n != "ruin-recreate"]
    if unknown:
        raise ValueError(f"unknown improvement strategies: {unknown}")
    out: list[ImprovementStrategy] = list(local)
    if "ruin-recreate" in names:
        out.append(RuinRecreateStrategy(local=[registry[x.name]() for x in local]))
    return out
