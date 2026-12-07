"""Optimisation subsystem: matrix, construction, improvement, feasibility."""

from __future__ import annotations

import time

import pytest

from route_optimizer.optimizer import (
    CancelToken,
    ConstraintSet,
    DepotInfo,
    DistanceMatrix,
    DistanceMatrixBuilder,
    FeasibilityChecker,
    GeoPoint,
    MatrixCache,
    OptimizationRequest,
    OrderInfo,
    RouteOptimizer,
    SavingsHeuristic,
    SearchContext,
    Solution,
    SolutionRoute,
    SolverConfig,
    VehicleInfo,
)
from route_optimizer.optimizer.instances import parse_solomon, random_request

H = 3600
ENGINES = ["native", "ortools"]


def line_request(windows=None, capacity=100, demands=None, max_shift_h=10, n_vehicles=1):
    """Orders on a straight line east of the depot, 1 km apart (custom matrix)."""
    n = len(demands or windows or [0, 0, 0])
    demands = demands or [10] * n
    windows = windows or [(8 * H, 18 * H)] * n
    orders = [
        OrderInfo(id=f"o{k}", location=GeoPoint(0, k + 1), demand=demands[k], service_s=0, window_start=windows[k][0], window_end=windows[k][1])
        for k in range(n)
    ]
    req = OptimizationRequest(
        depot=DepotInfo("d", GeoPoint(0, 0), 8 * H, 20 * H),
        orders=orders,
        vehicles=[VehicleInfo(f"v{i}", capacity, max_shift_h * H) for i in range(n_vehicles)],
        time_limit_sec=2,
    )
    size = n + 1
    dist = [[abs(i - j) * 1000 for j in range(size)] for i in range(size)]
    tt = [[abs(i - j) * 600 for j in range(size)] for i in range(size)]  # 10 min per km
    return req, DistanceMatrix(dist, tt, "custom")


# ------------------------------------------------------------------ 2.1
def test_haversine_known_distance():
    # Jaipur to Delhi is roughly 240 km in a straight line.
    d = DistanceMatrixBuilder.haversine(GeoPoint(26.9124, 75.7873), GeoPoint(28.6139, 77.2090))
    assert 230_000 < d < 245_000


def test_matrix_symmetric_with_circuity_and_speed():
    b = DistanceMatrixBuilder(metric="haversine", circuity_factor=1.3, average_speed_kmh=36)
    m = b.build([GeoPoint(26.9, 75.8), GeoPoint(26.95, 75.85), GeoPoint(26.88, 75.7)])
    assert m.size == 3 and m.distance[0][1] == m.distance[1][0] > 0
    assert m.get_travel_time(0, 1) == pytest.approx(m.get_distance(0, 1) / 10, abs=1)  # 36 km/h = 10 m/s
    assert m.estimated


def test_osrm_failure_falls_back_to_estimate():
    b = DistanceMatrixBuilder(metric="osrm", osrm_url="http://127.0.0.1:9", timeout_s=0.5)
    m = b.build([GeoPoint(26.9, 75.8), GeoPoint(26.95, 75.85)])
    assert m.source == "haversine" and m.distance[0][1] > 0


def test_matrix_cache_slices_day_matrix(tmp_path):
    calls = []
    b = DistanceMatrixBuilder()
    orig = b.build
    b.build = lambda pts: calls.append(len(pts)) or orig(pts)
    cache = MatrixCache(tmp_path, b)
    pts = [GeoPoint(26.9, 75.8), GeoPoint(26.95, 75.85), GeoPoint(26.88, 75.7)]
    full = cache.get("2026-10-12", pts)
    sub = cache.get("2026-10-12", [pts[2], pts[0]])
    assert calls == [3]
    assert sub.distance[0][1] == full.distance[2][0]


# ------------------------------------------------------------------ 2.4
def test_capacity_violation_detected():
    req, m = line_request(demands=[60, 60], capacity=100)
    cs = ConstraintSet(req, m)
    assert not cs.is_feasible([1, 2], 0)
    assert FeasibilityChecker(cs).check_capacity([1], 0)
    assert any("Capacity" in v for v in cs.violations([1, 2], 0))


def test_time_window_late_and_waiting():
    # Stop 1 opens at 10:00; arriving at 08:10 means waiting 110 minutes.
    req, m = line_request(windows=[(10 * H, 11 * H), (8 * H, 9 * H)])
    cs = ConstraintSet(req, m)
    sched = cs.schedule_from(0, 8 * H, [1, 2], 0)
    assert sched.stops[0].wait == 110 * 60
    # Visiting 1 first makes 2 late (its window closes at 09:00).
    assert not cs.is_feasible([1, 2], 0)
    assert cs.is_feasible([2, 1], 0)


def test_late_departure_shortens_route_to_fit_shift():
    # Single stop with an afternoon window: leaving at opening (08:00) would
    # mean a 6 h wait and a 6h20 route, but leaving later fits a 1 h shift.
    req, m = line_request(windows=[(14 * H, 15 * H)], max_shift_h=1)
    cs = ConstraintSet(req, m)
    assert cs.is_feasible([1], 0)
    sched = cs.schedule([1], 0)
    assert sched.stops[0].wait == 0 and sched.duration == 20 * 60
    assert sched.depart_depot == 14 * H - 10 * 60


def test_shift_and_depot_close_violations():
    req, m = line_request(windows=[(19 * H + 55 * 60, 20 * H)])  # back at 20:05, after the 20:00 close
    cs = ConstraintSet(req, m)
    assert not cs.is_feasible([1], 0)
    assert "Depot hours" in cs.singleton_reason(1) or "Time window" in cs.singleton_reason(1)


def test_validate_flags_duplicates_and_missing():
    req, m = line_request()
    checker = FeasibilityChecker(ConstraintSet(req, m))
    bad = Solution(routes=[SolutionRoute(0, [1, 1])], unassigned={})
    kinds = {v.kind for v in checker.validate(bad)}
    assert {"duplicate", "missing"} <= kinds


def test_locks_enforced():
    req, m = line_request(n_vehicles=2)
    req.orders[0] = OrderInfo(**{**req.orders[0].__dict__, "locked_vehicle": "v1", "locked_position": 1})
    req = OptimizationRequest(req.depot, req.orders, req.vehicles)
    cs = ConstraintSet(req, m)
    assert not cs.is_feasible([1], 0)  # wrong vehicle
    assert not cs.is_feasible([2, 1], 1)  # wrong position
    assert cs.is_feasible([1, 2], 1)


# ------------------------------------------------------------------ 2.2 / 2.3
def test_savings_merges_line_into_one_route():
    req, m = line_request()
    cs = ConstraintSet(req, m)
    ctx = SearchContext(m, FeasibilityChecker(cs), deadline=time.monotonic() + 5)
    sol = SavingsHeuristic().build(req, ctx)
    used = [r for r in sol.routes if r.nodes]
    assert len(used) == 1 and sorted(used[0].nodes) == [1, 2, 3]
    assert m.route_distance(used[0].nodes) == 6000  # out 3 km and back


@pytest.mark.parametrize("engine", ENGINES)
def test_engines_feasible_on_random_city(engine):
    req = random_request(30, 4, seed=11)
    res = RouteOptimizer(SolverConfig.for_engine(engine, 3)).solve(req)
    assert res.feasible, [str(v) for v in res.violations]
    assert res.stops_served + len(res.unassigned) == 30
    # every routed order appears exactly once
    ids = [o for r in res.routes for o in r.order_ids]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("engine", ENGINES)
def test_infeasible_order_reported_with_reason(engine):
    req, m = line_request(demands=[10, 500, 10], capacity=100)
    res = RouteOptimizer(SolverConfig.for_engine(engine, 2)).solve(req, matrix=m)
    assert res.feasible
    assert list(res.unassigned) == ["o1"]
    assert "Capacity" in res.unassigned["o1"]


def test_native_improvement_never_worse_than_construction():
    req = random_request(40, 4, seed=5)
    res = RouteOptimizer(SolverConfig.for_engine("native", 2)).solve(req)
    assert res.total_distance <= res.initial_distance


def test_cancel_stops_run_quickly():
    req = random_request(60, 5, seed=2)
    tok = CancelToken()
    tok.cancel()
    t0 = time.monotonic()
    res = RouteOptimizer(SolverConfig.for_engine("native", 30)).solve(req, cancel=tok)
    assert res.cancelled and time.monotonic() - t0 < 10


def test_request_validation():
    req, _ = line_request()
    req.vehicles[0] = VehicleInfo("v0", 0, 3600)
    assert any("capacity" in e for e in req.validate())
    with pytest.raises(ValueError):
        RouteOptimizer().solve(req)


SOLOMON_SNIPPET = """C101

VEHICLE
NUMBER     CAPACITY
  25         200

CUSTOMER
CUST NO.  XCOORD.   YCOORD.    DEMAND   READY TIME  DUE DATE   SERVICE   TIME

    0      40         50          0          0       1236          0
    1      45         68         10        912        967         90
    2      45         70         30        825        870         90
    3      42         66         10         65        146         90
    4      42         68         10        727        782         90
    5      42         65         10         15         67         90
"""


def test_solomon_parser_and_solve():
    req, m = parse_solomon(SOLOMON_SNIPPET)
    assert req.get_stop_count() == 5 and len(req.vehicles) == 25 and req.vehicles[0].capacity == 200
    assert m.distance[0][1] == int(((5**2 + 18**2) ** 0.5) * 10)
    res = RouteOptimizer(SolverConfig.for_engine("native", 2)).solve(req, matrix=m)
    assert res.feasible and not res.unassigned
