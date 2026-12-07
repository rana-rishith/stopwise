"""Instance generators and the Solomon benchmark parser (SRS QUA-6).

Keywords and short forms used in this file
------------------------------------------
Solomon : standard VRPTW benchmark instances (C101, R101, ...) from Solomon (1987)
BKS     : best-known solution of a benchmark instance
TW      : time window - earliest and latest time service may start at a stop
matrix  : DistanceMatrix: pairwise distances (m) and travel times (s) between all nodes
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import math
import random

from route_optimizer.optimizer.matrix import DistanceMatrix
from route_optimizer.optimizer.request import DepotInfo, GeoPoint, OptimizationRequest, OrderInfo, VehicleInfo

JAIPUR_DEPOT = GeoPoint(26.9124, 75.7873)  # central Jaipur, demo data only
H = 3600


def random_points(n: int, seed: int, center: GeoPoint = JAIPUR_DEPOT, radius_km: float = 12.0) -> list[GeoPoint]:
    """Uniform random points in a disc of radius_km around the centre (sqrt for even density)."""
    rng = random.Random(seed)
    pts = []
    for _ in range(n):
        r = radius_km * math.sqrt(rng.random())
        theta = rng.random() * 2 * math.pi
        dlat = (r * math.cos(theta)) / 111.0
        dlng = (r * math.sin(theta)) / (111.0 * math.cos(math.radians(center.lat)))
        pts.append(GeoPoint(round(center.lat + dlat, 6), round(center.lng + dlng, 6)))
    return pts


def random_request(
    n_orders: int = 30,
    n_vehicles: int = 4,
    seed: int = 7,
    radius_km: float = 12.0,
    capacities: list[int] | None = None,
    max_shift_h: float = 9.0,
    time_limit_sec: int = 5,
) -> OptimizationRequest:
    """Reproducible random city request with mixed time windows."""
    rng = random.Random(seed)
    windows = [(9 * H, 12 * H), (12 * H, 15 * H), (14 * H, 18 * H), (9 * H, 18 * H)]
    orders = []
    for k, p in enumerate(random_points(n_orders, seed, radius_km=radius_km)):
        tw = windows[rng.randrange(len(windows))]
        orders.append(
            OrderInfo(
                id=f"J{k + 1:03d}",
                location=p,
                demand=rng.randint(10, 60),
                service_s=rng.choice([5, 10, 15]) * 60,
                window_start=tw[0],
                window_end=tw[1],
            )
        )
    caps = list(capacities or [400, 400, 600, 800, 1000, 1000][:n_vehicles])
    while len(caps) < n_vehicles:
        caps.append(caps[-1])
    vehicles = [VehicleInfo(id=f"V{v + 1:02d}", capacity=caps[v], max_shift_s=int(max_shift_h * H)) for v in range(n_vehicles)]
    depot = DepotInfo(id="DEPOT", location=JAIPUR_DEPOT, open_s=7 * H, close_s=20 * H)
    return OptimizationRequest(depot=depot, orders=orders, vehicles=vehicles, time_limit_sec=time_limit_sec)


def parse_solomon(text: str, max_customers: int | None = None, n_vehicles: int | None = None, scale: int = 10):
    """Parse a Solomon VRPTW file into ``(request, matrix)``.

    Solomon instances use Euclidean distance and travel time equal to
    distance. Values are multiplied by ``scale`` (and truncated) to keep
    integer arithmetic with one decimal of precision. Divide reported
    distances by ``scale`` to compare with published results.
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    name = lines[0]
    n_veh = capacity = None
    rows: list[list[float]] = []
    for i, ln in enumerate(lines):
        up = ln.upper()
        if up.startswith("NUMBER") and "CAPACITY" in up:
            n_veh, capacity = (int(x) for x in lines[i + 1].split()[:2])
        parts = ln.split()
        if len(parts) == 7 and all(_is_number(p) for p in parts):
            rows.append([float(p) for p in parts])
    if n_veh is None or not rows:
        raise ValueError("not a Solomon instance")
    depot_row, cust = rows[0], rows[1:]
    if max_customers:
        cust = cust[:max_customers]
    pts = [(depot_row[1], depot_row[2])] + [(r[1], r[2]) for r in cust]
    n = len(pts)
    dist = [[0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i != j:
                dist[i][j] = int(math.floor(math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1]) * scale))
    matrix = DistanceMatrix(distance=dist, travel_time=[row[:] for row in dist], source="custom")
    orders = [
        OrderInfo(
            id=str(int(r[0])),
            location=GeoPoint(r[1], r[2]),
            demand=int(r[3]),
            window_start=int(r[4] * scale),
            window_end=int(r[5] * scale),
            service_s=int(r[6] * scale),
        )
        for r in cust
    ]
    depot = DepotInfo(id="0", location=GeoPoint(depot_row[1], depot_row[2]), open_s=int(depot_row[4] * scale), close_s=int(depot_row[5] * scale))
    horizon = depot.close_s - depot.open_s
    vehicles = [VehicleInfo(id=f"V{v + 1}", capacity=capacity, max_shift_s=horizon) for v in range(n_vehicles or n_veh)]
    req = OptimizationRequest(depot=depot, orders=orders, vehicles=vehicles, request_id=name)
    return req, matrix


def _is_number(s: str) -> bool:
    """True when the text parses as a float."""
    try:
        float(s)
        return True
    except ValueError:
        return False
