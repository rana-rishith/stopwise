"""Optimisation subsystem - DFD process 2.0, Class Diagram 2.

Standalone: depends on nothing in the web application (SRS OTH-8).

Keywords and short forms used in this file
------------------------------------------
CVRPTW   : Capacitated Vehicle Routing Problem with Time Windows - the planning problem this system
           solves
DFD      : data flow diagram; process 2.0 = route optimisation, 2.1-2.4 its sub-processes
OR-Tools : Google's open-source operations-research library; its routing solver is one engine
(Full list: GLOSSARY.md at the repository root.)
"""

from route_optimizer.optimizer.constraints import ConstraintSet, RouteSchedule, StopTiming, fmt_clock, fmt_duration
from route_optimizer.optimizer.construction import ConstructionStrategy, InitialRouteConstructor, SavingsHeuristic
from route_optimizer.optimizer.context import CancelToken, SearchContext
from route_optimizer.optimizer.feasibility import FeasibilityChecker, Violation
from route_optimizer.optimizer.improvement import (
    ExchangeStrategy,
    ImprovementStrategy,
    RelocateStrategy,
    RouteImprover,
    RuinRecreateStrategy,
    TwoOptStrategy,
)
from route_optimizer.optimizer.matrix import DistanceMatrix, DistanceMatrixBuilder, MatrixCache
from route_optimizer.optimizer.optimizer import OptimizationResult, RouteOptimizer
from route_optimizer.optimizer.ortools_strategy import OrToolsStrategy
from route_optimizer.optimizer.request import ENGINES, DepotInfo, GeoPoint, OptimizationRequest, OrderInfo, SolverConfig, VehicleInfo
from route_optimizer.optimizer.solution import PlannedRoute, Solution, SolutionRoute

__all__ = [
    "ENGINES",
    "CancelToken",
    "ConstraintSet",
    "ConstructionStrategy",
    "DepotInfo",
    "DistanceMatrix",
    "DistanceMatrixBuilder",
    "ExchangeStrategy",
    "FeasibilityChecker",
    "GeoPoint",
    "ImprovementStrategy",
    "InitialRouteConstructor",
    "MatrixCache",
    "OptimizationRequest",
    "OptimizationResult",
    "OrToolsStrategy",
    "OrderInfo",
    "PlannedRoute",
    "RelocateStrategy",
    "RouteImprover",
    "RouteOptimizer",
    "RouteSchedule",
    "RuinRecreateStrategy",
    "SavingsHeuristic",
    "SearchContext",
    "Solution",
    "SolutionRoute",
    "SolverConfig",
    "StopTiming",
    "TwoOptStrategy",
    "VehicleInfo",
    "Violation",
    "fmt_clock",
    "fmt_duration",
]
