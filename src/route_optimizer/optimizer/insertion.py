"""Cheapest feasible insertion, shared by construction repair, ruin-and-
recreate and the final "place any unassigned order" step.

Keywords and short forms used in this file
------------------------------------------
node     : a point in the matrix; 0 = depot, k = the k-th order of the request
feasible : satisfies every constraint: capacity, time windows, depot hours, shift, locks
lock     : dispatcher's pin of a stop to a vehicle or to a position, honoured on re-optimisation
           (REQ-26)
TW       : time window - earliest and latest time service may start at a stop
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from route_optimizer.optimizer.feasibility import FeasibilityChecker
from route_optimizer.optimizer.matrix import DistanceMatrix
from route_optimizer.optimizer.solution import SolutionRoute


def best_insertion(
    node: int, routes: list[SolutionRoute], matrix: DistanceMatrix, checker: FeasibilityChecker
) -> tuple[int, int, int] | None:
    """``(route_index, position, added_distance)`` of the cheapest feasible
    insertion of ``node``, or ``None`` when it fits nowhere."""
    d = matrix.distance
    c = checker.constraints
    lv = c.lock_vehicle[node]
    lp = c.lock_position[node]
    best: tuple[int, int, int] | None = None
    for ri, route in enumerate(routes):
        if lv is not None and route.vehicle != lv:
            continue
        seq = route.nodes
        positions = [lp - 1] if lp is not None else range(len(seq) + 1)
        for pos in positions:
            if pos > len(seq):
                continue
            prev = seq[pos - 1] if pos > 0 else 0
            nxt = seq[pos] if pos < len(seq) else 0
            # Extra distance of prev->node->nxt instead of prev->nxt.
            delta = d[prev][node] + d[node][nxt] - d[prev][nxt]
            if best is not None and delta >= best[2]:
                continue  # cheaper option already found; skip the feasibility check
            if checker.is_feasible(seq[:pos] + [node] + seq[pos:], route.vehicle):
                best = (ri, pos, delta)
    return best


def insertion_order(nodes: list[int], checker: FeasibilityChecker) -> list[int]:
    """Hardest first: locked, high priority, tight window, heavy."""
    c = checker.constraints
    req = c.req

    def key(n: int):
        """Sort key: position-locked first (by vehicle, then position, so position 1
        goes in before position 2), then vehicle-locked, then the hardest orders:
        tight window, heavy demand; priority only breaks remaining ties."""
        o = req.orders[n - 1]
        lp = c.lock_position[n]
        lv = c.lock_vehicle[n]
        return (
            0 if lp is not None else 1,
            lv if lp is not None else -1,
            lp if lp is not None else 0,
            0 if lv is not None else 1,
            c.tw[n][1] - c.tw[n][0],
            -c.demand[n],
            -o.priority,
            n,
        )

    return sorted(nodes, key=key)


def insert_all(
    nodes: list[int],
    routes: list[SolutionRoute],
    matrix: DistanceMatrix,
    checker: FeasibilityChecker,
    deadline: float | None = None,
) -> list[int]:
    """Insert ``nodes`` greedily. Returns the nodes that did not fit."""
    import time

    leftover: list[int] = []
    for n in insertion_order(nodes, checker):
        if deadline is not None and time.monotonic() > deadline:
            leftover.append(n)  # time budget used up: report instead of overrunning
            continue
        hit = best_insertion(n, routes, matrix, checker)
        if hit is None:
            leftover.append(n)
            continue
        ri, pos, _ = hit
        routes[ri].nodes.insert(pos, n)
    return leftover
