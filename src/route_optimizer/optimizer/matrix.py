"""DFD process 2.1 - Build Distance Matrix (Class Diagram 2).

``DistanceMatrix`` is a transient runtime object (it is not an ERD entity).

Three metrics are supported (SRS REQ-17, CON-3, OTH-9):

* ``osrm``      - road-network travel distances and durations from an OSRM
                  server's Table service. Free; the public demo server is
                  the default and a self-hosted one can be configured.
* ``ors``       - the same from the OpenRouteService Matrix API. Free plan
                  with a personal API key (RO_ORS_API_KEY in .env, never in
                  git). Steadier than the shared OSRM demo server.
* ``haversine`` - great-circle distance x a circuity factor, at a fixed
                  average speed. Fully offline. Used as the documented
                  fallback whenever the routing service fails, and the
                  resulting plan is marked as using estimated travel times.

``MatrixCache`` keeps one matrix per planning date on disk, so plan review,
manual adjustments and live ETA updates reuse it instead of calling the
routing service again (REQ-17, CON-4).

Keywords and short forms used in this file
------------------------------------------
matrix          : DistanceMatrix: pairwise distances (m) and travel times (s) between all nodes
haversine       : great-circle (straight-line over the Earth) distance between two coordinates
circuity factor : multiplier turning straight-line distance into an estimate of road distance
                  (default 1.3)
OSRM            : Open Source Routing Machine - free road-network routing server (Table service
                  gives travel matrices)
ORS             : OpenRouteService - hosted routing API (Heidelberg Institute for Geoinformation
                  Technology); free plan needs an API key
API key         : secret string that identifies your account to a web service; read from the
                  environment, never committed
WGS 84          : World Geodetic System 1984, the coordinate system used by GPS and web maps
node            : a point in the matrix; 0 = depot, k = the k-th order of the request
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from route_optimizer.optimizer.request import GeoPoint

log = logging.getLogger(__name__)
EARTH_RADIUS_M = 6_371_000.0


@dataclass
class DistanceMatrix:
    distance: list[list[int]]  # metres
    travel_time: list[list[int]]  # seconds
    source: str = "haversine"  # "osrm" | "ors" | "haversine" | "mixed" | "custom"

    @property
    def size(self) -> int:
        """Number of nodes (depot + orders)."""
        return len(self.distance)

    def get_distance(self, i: int, j: int) -> int:
        """Metres from node i to node j."""
        return self.distance[i][j]

    def get_travel_time(self, i: int, j: int) -> int:
        """Seconds from node i to node j."""
        return self.travel_time[i][j]

    @property
    def estimated(self) -> bool:
        """True when any value came from the straight-line fallback."""
        return self.source in ("haversine", "mixed")

    def route_distance(self, nodes: Sequence[int]) -> int:
        """Distance of depot -> nodes -> depot."""
        if not nodes:
            return 0
        d = self.distance
        total = d[0][nodes[0]] + d[nodes[-1]][0]
        for a, b in zip(nodes, nodes[1:], strict=False):
            total += d[a][b]
        return total

    def submatrix(self, index: Sequence[int]) -> DistanceMatrix:
        """Matrix restricted to the given node indices, in that order."""
        return DistanceMatrix(
            distance=[[self.distance[i][j] for j in index] for i in index],
            travel_time=[[self.travel_time[i][j] for j in index] for i in index],
            source=self.source,
        )


class DistanceMatrixBuilder:
    def __init__(
        self,
        metric: str = "haversine",
        circuity_factor: float = 1.3,
        average_speed_kmh: float = 30.0,
        osrm_url: str = "https://router.project-osrm.org",
        osrm_profile: str = "driving",
        timeout_s: float = 20.0,
        max_table_coords: int = 100,
        ors_api_key: str = "",
        ors_url: str = "https://api.openrouteservice.org",
        ors_profile: str = "driving-car",
    ):
        """Choose the metric and its parameters (circuity, speed, OSRM or ORS server)."""
        if metric not in ("haversine", "osrm", "ors"):
            raise ValueError("metric must be 'haversine', 'osrm' or 'ors'")
        if circuity_factor < 1.0:
            raise ValueError("circuity_factor must be >= 1.0")
        if average_speed_kmh <= 0:
            raise ValueError("average_speed_kmh must be positive")
        self.metric = metric
        self.circuity_factor = circuity_factor
        self.speed_mps = average_speed_kmh * 1000 / 3600
        self.osrm_url = osrm_url.rstrip("/")
        self.osrm_profile = osrm_profile
        self.timeout_s = timeout_s
        self.max_table_coords = max_table_coords
        self.ors_api_key = ors_api_key  # secret: only ever sent in the Authorization header
        self.ors_url = ors_url.rstrip("/")
        self.ors_profile = ors_profile
        self.nodes: list[GeoPoint] = []

    # --- Class Diagram 2 operations -------------------------------------
    @staticmethod
    def haversine(a: GeoPoint, b: GeoPoint) -> float:
        """Great-circle distance in metres."""
        phi1, phi2 = math.radians(a.lat), math.radians(b.lat)
        dphi = phi2 - phi1
        dlmb = math.radians(b.lng - a.lng)
        h = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
        return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))

    def build(self, nodes: Sequence[GeoPoint] | None = None) -> DistanceMatrix:
        """DFD 2.1: build the matrix; falls back to the haversine estimate if the routing service fails."""
        if nodes is not None:
            self.nodes = list(nodes)
        if self.metric in ("osrm", "ors"):
            try:
                return self._osrm(self.nodes) if self.metric == "osrm" else self._ors(self.nodes)
            except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError) as exc:
                log.warning("routing service unavailable, using straight-line estimate: %s", exc)
        return self._haversine(self.nodes)

    # --- providers -------------------------------------------------------
    def _haversine(self, nodes: Sequence[GeoPoint]) -> DistanceMatrix:
        """All-pairs straight-line distance x circuity, time = distance / speed."""
        n = len(nodes)
        dist = [[0] * n for _ in range(n)]
        time = [[0] * n for _ in range(n)]
        for i in range(n):
            for j in range(i + 1, n):
                metres = self.haversine(nodes[i], nodes[j]) * self.circuity_factor
                d = int(round(metres))
                t = int(round(metres / self.speed_mps))
                dist[i][j] = dist[j][i] = d
                time[i][j] = time[j][i] = t
        return DistanceMatrix(distance=dist, travel_time=time, source="haversine")

    def _osrm(self, nodes: Sequence[GeoPoint]) -> DistanceMatrix:
        """OSRM Table service, split into blocks so each request stays under
        the server's coordinate limit (100 on the public demo server)."""
        n = len(nodes)
        dist = [[0] * n for _ in range(n)]
        time = [[0] * n for _ in range(n)]
        # The demo server accepts ~100 coordinates per request, so the n x n
        # matrix is filled block by block: each request sends one block of
        # sources and one block of destinations (<= 50 + 50 coordinates).
        block = max(1, self.max_table_coords // 2)
        fallback_cells = 0
        for i0 in range(0, n, block):
            src = list(range(i0, min(n, i0 + block)))
            for j0 in range(0, n, block):
                dst = list(range(j0, min(n, j0 + block)))
                coords = list(dict.fromkeys(src + dst))
                pos = {k: p for p, k in enumerate(coords)}
                path = ";".join(f"{nodes[k].lng:.6f},{nodes[k].lat:.6f}" for k in coords)
                url = (
                    f"{self.osrm_url}/table/v1/{self.osrm_profile}/{path}"
                    f"?annotations=duration,distance"
                    f"&sources={';'.join(str(pos[k]) for k in src)}"
                    f"&destinations={';'.join(str(pos[k]) for k in dst)}"
                )
                req = urllib.request.Request(url, headers={"User-Agent": "route-optimizer/1.0 (academic project)"})
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if data.get("code") != "Ok":
                    raise ValueError(f"OSRM error: {data.get('code')} {data.get('message', '')}")
                for a, i in enumerate(src):
                    for b, j in enumerate(dst):
                        if i == j:
                            continue
                        dv = data["distances"][a][b]
                        tv = data["durations"][a][b]
                        if dv is None or tv is None:  # unroutable pair (e.g. island): estimate it
                            metres = self.haversine(nodes[i], nodes[j]) * self.circuity_factor
                            dv, tv = metres, metres / self.speed_mps
                            fallback_cells += 1
                        dist[i][j] = int(round(dv))
                        time[i][j] = int(round(tv))
        return DistanceMatrix(distance=dist, travel_time=time, source="mixed" if fallback_cells else "osrm")

    def _ors(self, nodes: Sequence[GeoPoint]) -> DistanceMatrix:
        """OpenRouteService Matrix API (POST /v2/matrix/{profile}).

        The free plan allows at most 3,500 source x destination pairs per
        request, so the matrix is filled in 50 x 50 blocks (2,500 pairs).
        The key goes in the Authorization header, never in the URL, so it
        does not end up in proxy or server logs.
        """
        if not self.ors_api_key:
            raise ValueError("RO_ORS_API_KEY is not set")
        n = len(nodes)
        dist = [[0] * n for _ in range(n)]
        time = [[0] * n for _ in range(n)]
        block = 50
        fallback_cells = 0
        url = f"{self.ors_url}/v2/matrix/{self.ors_profile}"
        for i0 in range(0, n, block):
            src = list(range(i0, min(n, i0 + block)))
            for j0 in range(0, n, block):
                dst = list(range(j0, min(n, j0 + block)))
                coords = list(dict.fromkeys(src + dst))
                pos = {k: p for p, k in enumerate(coords)}
                body = {
                    "locations": [[round(nodes[k].lng, 6), round(nodes[k].lat, 6)] for k in coords],  # ORS wants [lng, lat]
                    "sources": [pos[k] for k in src],
                    "destinations": [pos[k] for k in dst],
                    "metrics": ["distance", "duration"],
                    "units": "m",
                }
                req = urllib.request.Request(
                    url,
                    data=json.dumps(body).encode("utf-8"),
                    method="POST",
                    headers={
                        "Authorization": self.ors_api_key,
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "User-Agent": "route-optimizer/1.0 (academic project)",
                    },
                )
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if "error" in data:
                    raise ValueError(f"ORS error: {data['error']}")
                for a, i in enumerate(src):
                    for b, j in enumerate(dst):
                        if i == j:
                            continue
                        dv = data["distances"][a][b]
                        tv = data["durations"][a][b]
                        if dv is None or tv is None:  # unroutable pair: estimate it
                            metres = self.haversine(nodes[i], nodes[j]) * self.circuity_factor
                            dv, tv = metres, metres / self.speed_mps
                            fallback_cells += 1
                        dist[i][j] = int(round(dv))
                        time[i][j] = int(round(tv))
        return DistanceMatrix(distance=dist, travel_time=time, source="mixed" if fallback_cells else "ors")


class MatrixCache:
    """One cached matrix per (planning date, metric), stored as JSON.

    ``get(points)`` returns a matrix for exactly ``points`` (in that order),
    slicing the cached day matrix when every point is already in it and
    rebuilding the day matrix for the union of points otherwise.
    """

    def __init__(self, directory: Path, builder: DistanceMatrixBuilder):
        """Cache folder and the builder used on a miss."""
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.builder = builder

    def _path(self, key: str) -> Path:
        """Cache file name for a date and metric."""
        safe = hashlib.sha1(f"{key}|{self.builder.metric}".encode()).hexdigest()[:16]
        return self.dir / f"matrix-{key}-{self.builder.metric}-{safe}.json"

    @staticmethod
    def _k(p: GeoPoint) -> str:
        """Stable text key for a point."""
        return f"{p.lat:.6f},{p.lng:.6f}"

    def get(self, key: str, points: Sequence[GeoPoint]) -> DistanceMatrix:
        """Matrix for exactly these points, from cache when possible (REQ-17, CON-4)."""
        path = self._path(key)
        cached = None
        if path.is_file():
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cached = None
        wanted = [self._k(p) for p in points]
        if cached:
            index = {k: i for i, k in enumerate(cached["points"])}
            if all(k in index for k in wanted):
                full = DistanceMatrix(cached["distance"], cached["travel_time"], cached["source"])
                return full.submatrix([index[k] for k in wanted])
            keys = list(dict.fromkeys(cached["points"] + wanted))
        else:
            keys = list(dict.fromkeys(wanted))
        pts = [GeoPoint(*map(float, k.split(","))) for k in keys]
        full = self.builder.build(pts)
        if self.builder.metric != "haversine" and full.source == "haversine":
            # Routing service was down: use the estimate now, but do not
            # cache it, so the next request tries the service again.
            index = {k: i for i, k in enumerate(keys)}
            return full.submatrix([index[k] for k in wanted])
        try:
            path.write_text(
                json.dumps(
                    {"points": keys, "distance": full.distance, "travel_time": full.travel_time, "source": full.source}
                ),
                encoding="utf-8",
            )
        except OSError as exc:  # pragma: no cover - cache is best effort
            log.warning("could not write matrix cache: %s", exc)
        index = {k: i for i, k in enumerate(keys)}
        return full.submatrix([index[k] for k in wanted])
