"""Engine benchmark (SRS QUA-6, PER-1).

Runs both engines on the same instances and prints distance, vehicles,
unassigned orders and run time. With ``--solomon`` it also runs a
published Solomon VRPTW instance (download e.g. C101.txt from the SINTEF
TOP benchmark site); divide its distance by 10 to compare with the
best-known value, because coordinates are scaled x10 to keep integers.

Keywords and short forms used in this file
------------------------------------------
Solomon  : standard VRPTW benchmark instances (C101, R101, ...) from Solomon (1987)
BKS      : best-known solution of a benchmark instance
OR-Tools : Google's open-source operations-research library; its routing solver is one engine
matrix   : DistanceMatrix: pairwise distances (m) and travel times (s) between all nodes
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import statistics
from pathlib import Path

from route_optimizer.optimizer import RouteOptimizer, SolverConfig
from route_optimizer.optimizer.instances import parse_solomon, random_request


def _row(name, res, scale=1000.0, unit="km"):
    """Format one benchmark result line."""
    return (
        f"{name:<10} {res.total_distance / scale:>10.1f} {unit:<3} {res.vehicles_used:>4} veh "
        f"{len(res.unassigned):>4} unassigned {res.runtime_s:>7.1f}s  feasible={res.feasible}"
    )


def run(n: int = 50, seeds: int = 3, time_limit: int = 10, solomon: str | None = None, vehicles: int = 5) -> None:
    """Run both engines on random instances (and optionally a Solomon file) and print a comparison."""
    print(f"Random Jaipur-style instances: {n} orders, {vehicles} vehicles, {time_limit}s budget\n")
    gaps = []
    for seed in range(1, seeds + 1):
        req = random_request(n, vehicles, seed=seed, time_limit_sec=time_limit)
        res = {e: RouteOptimizer(SolverConfig.for_engine(e, time_limit)).solve(req) for e in ("native", "ortools")}
        print(f"seed {seed}")
        for e, r in res.items():
            print("  " + _row(e, r))
        if not res["native"].unassigned and not res["ortools"].unassigned:
            gaps.append(100.0 * (res["native"].total_distance - res["ortools"].total_distance) / res["ortools"].total_distance)
    if gaps:
        print(f"\nnative vs OR-Tools distance gap: mean {statistics.mean(gaps):+.1f}% (negative = native shorter)")

    if solomon:
        text = Path(solomon).read_text(encoding="utf-8")
        req, matrix = parse_solomon(text)
        print(f"\nSolomon {req.request_id}: {req.get_stop_count()} customers, {len(req.vehicles)} vehicles")
        for e in ("native", "ortools"):
            r = RouteOptimizer(SolverConfig.for_engine(e, time_limit)).solve(req, matrix=matrix)
            print("  " + _row(e, r, scale=10.0, unit=""))
