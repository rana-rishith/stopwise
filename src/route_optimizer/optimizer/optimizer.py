"""RouteOptimizer - the facade over DFD process 2.0 (Class Diagram 2).

    solve(request)
      |- buildMatrix()   2.1  DistanceMatrixBuilder -> DistanceMatrix
      |- construct()     2.2  InitialRouteConstructor -> ConstructionStrategy
      |- improve(s)      2.3  RouteImprover -> ImprovementStrategy...
      '- isFeasible(s)   2.4  FeasibilityChecker -> ConstraintSet

Matches Figure 5.2: load data, build the matrix, construct, loop the
improvement until the time budget expires, check feasibility, return the
solution with any unassigned orders and their reasons.

Keywords and short forms used in this file
------------------------------------------
facade   : one simple class (RouteOptimizer) in front of a subsystem
DFD      : data flow diagram; process 2.0 = route optimisation, 2.1-2.4 its sub-processes
matrix   : DistanceMatrix: pairwise distances (m) and travel times (s) between all nodes
OR-Tools : Google's open-source operations-research library; its routing solver is one engine
VND      : variable neighbourhood descent - apply several move types in turn until none improves
ILS      : iterated local search - perturb the best solution, re-optimise, keep it if better
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from route_optimizer.optimizer.constraints import ConstraintSet
from route_optimizer.optimizer.construction import InitialRouteConstructor, SavingsHeuristic
from route_optimizer.optimizer.context import CancelToken, SearchContext
from route_optimizer.optimizer.feasibility import FeasibilityChecker, Violation
from route_optimizer.optimizer.improvement import RouteImprover, make_strategies
from route_optimizer.optimizer.matrix import DistanceMatrix, DistanceMatrixBuilder
from route_optimizer.optimizer.ortools_strategy import OrToolsStrategy
from route_optimizer.optimizer.request import OptimizationRequest, SolverConfig
from route_optimizer.optimizer.solution import PlannedRoute, Solution


@dataclass
class OptimizationResult:
    """Everything the application stores and shows about one run (REQ-20)."""

    solution: Solution
    routes: list[PlannedRoute]
    unassigned: dict[str, str]  # order id -> reason
    total_distance: int
    total_duration: int
    vehicles_used: int
    stops_served: int
    runtime_s: float
    feasible: bool
    cancelled: bool
    travel_source: str
    violations: list[Violation] = field(default_factory=list)
    initial_distance: int | None = None
    stats: dict = field(default_factory=dict)

    @property
    def improvement_pct(self) -> float | None:
        """How much shorter the final plan is than the first construction, in %."""
        if not self.initial_distance:
            return None
        return round(100.0 * (self.initial_distance - self.total_distance) / self.initial_distance, 2)


class RouteOptimizer:
    def __init__(self, config: SolverConfig | None = None, matrix_builder: DistanceMatrixBuilder | None = None):
        """Compose the four sub-process objects from the SolverConfig."""
        self.config = config or SolverConfig()
        self.matrix_builder = matrix_builder or DistanceMatrixBuilder()
        self.matrix: DistanceMatrix | None = None
        self.constraints: ConstraintSet | None = None
        self.checker: FeasibilityChecker | None = None
        self.constructor = InitialRouteConstructor(
            OrToolsStrategy() if self.config.construction == "ortools" else SavingsHeuristic()
        )
        self.improver = RouteImprover(make_strategies(self.config.improvement), self.config.max_iterations)
        self._ctx: SearchContext | None = None

    # --- Class Diagram 2 operations -------------------------------------
    def build_matrix(self, request: OptimizationRequest) -> DistanceMatrix:
        """DFD 2.1."""
        return self.matrix_builder.build(request.points())

    def construct(self, request: OptimizationRequest) -> Solution:
        """DFD 2.2."""
        return self.constructor.construct(request, self._ctx)

    def improve(self, s: Solution) -> Solution:
        """DFD 2.3."""
        return self.improver.improve(s, self._ctx)

    def is_feasible(self, s: Solution) -> bool:
        """DFD 2.4: True when the audit finds no violation."""
        return not self.checker.validate(s)

    def solve(
        self,
        request: OptimizationRequest,
        matrix: DistanceMatrix | None = None,
        cancel: CancelToken | None = None,
        on_progress=None,
    ) -> OptimizationResult:
        """Run 2.1 -> 2.2 -> 2.3 -> 2.4 within the time budget and return the result."""
        errors = request.validate()
        if errors:
            raise ValueError("invalid optimisation request: " + "; ".join(errors))
        t0 = time.monotonic()
        budget = float(self.config.time_limit_s)

        on_progress and on_progress("matrix", {})
        self.matrix = matrix or self.build_matrix(request)  # 2.1
        self.constraints = ConstraintSet(request, self.matrix, self.config.allow_late_arrival)
        self.checker = FeasibilityChecker(self.constraints)
        self._ctx = SearchContext(
            matrix=self.matrix,
            checker=self.checker,
            deadline=t0 + budget,
            cancel=cancel or CancelToken(),
            on_progress=on_progress,
            seed=self.config.seed,
        )

        if self.config.construction == "ortools":
            # OR-Tools improves internally with guided local search; give it
            # most of the budget and keep a short polish for the native moves.
            self._ctx.deadline = t0 + budget * (0.9 if self.config.improvement else 1.0)
        solution = self.construct(request)  # 2.2
        initial = sum(self.matrix.route_distance(r.nodes) for r in solution.routes)
        self._ctx.deadline = t0 + budget
        solution = self.improve(solution)  # 2.3
        solution.evaluate(self.constraints)

        violations = self.checker.validate(solution)  # 2.4
        plan = solution.to_route_plan(self.constraints)
        stats = {"construction": self.constructor.strategy.name, **self.improver.stats()}
        if isinstance(self.constructor.strategy, OrToolsStrategy):
            stats["ortools_status"] = self.constructor.strategy.status
            stats["ortools_solutions"] = self.constructor.strategy.solutions_found
        return OptimizationResult(
            solution=solution,
            routes=plan,
            unassigned={request.order_id(n): r for n, r in sorted(solution.unassigned.items())},
            total_distance=solution.total_distance,
            total_duration=solution.total_duration,
            vehicles_used=solution.vehicles_used,
            stops_served=sum(len(p.order_ids) for p in plan),
            runtime_s=round(time.monotonic() - t0, 3),
            feasible=not violations,
            cancelled=self._ctx.cancel.cancelled,
            travel_source=self.matrix.source,
            violations=violations,
            initial_distance=initial,
            stats=stats,
        )
