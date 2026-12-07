"""Builds distance matrices for the application, with the per-date cache.

Keywords and short forms used in this file
------------------------------------------
matrix    : DistanceMatrix: pairwise distances (m) and travel times (s) between all nodes
OSRM      : Open Source Routing Machine - free road-network routing server (Table service gives
            travel matrices)
ORS       : OpenRouteService - hosted routing API, free plan with an API key (RO_ORS_API_KEY)
haversine : great-circle (straight-line over the Earth) distance between two coordinates
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from datetime import date

from route_optimizer.core.config import Settings
from route_optimizer.optimizer import DistanceMatrix, DistanceMatrixBuilder, GeoPoint, MatrixCache


def make_builder(settings: Settings) -> DistanceMatrixBuilder:
    """DistanceMatrixBuilder configured from settings."""
    return DistanceMatrixBuilder(
        metric=settings.routing_provider,
        circuity_factor=settings.circuity_factor,
        average_speed_kmh=settings.average_speed_kmh,
        osrm_url=settings.osrm_url,
        ors_api_key=settings.ors_api_key,
    )


def matrix_for(settings: Settings, day: date, points: list[GeoPoint]) -> DistanceMatrix:
    """Matrix for these points using the per-date cache."""
    cache = MatrixCache(settings.cache_dir, make_builder(settings))
    return cache.get(day.isoformat(), points)
