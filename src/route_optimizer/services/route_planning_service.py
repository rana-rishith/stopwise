"""RoutePlanningService (Class Diagram 3) - SRS 4.3 and 4.4.

The only class that talks to the optimisation subsystem: it turns stored
Orders and Vehicles into an OptimizationRequest, calls
RouteOptimizer.solve(), and persists the returned Solution as Route and
RouteStop records (Figure 5.1, "Persist routes, stops and ETAs").

Plan life cycle (BR-1): a plan is the set of routes for one date.
DRAFT -> APPROVED -> DISPATCHED -> IN_PROGRESS -> COMPLETED; the only way
back is recalling a dispatched plan before any stop is completed.

Keywords and short forms used in this file
------------------------------------------
CVRPTW : Capacitated Vehicle Routing Problem with Time Windows - the planning problem this system
         solves
lock   : dispatcher's pin of a stop to a vehicle or to a position, honoured on re-optimisation
         (REQ-26)
matrix : DistanceMatrix: pairwise distances (m) and travel times (s) between all nodes
BR-n   : business rule in the SRS
facade : one simple class (RouteOptimizer) in front of a subsystem
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from route_optimizer.core import audit
from route_optimizer.core.config import Settings
from route_optimizer.integrations.routing import make_builder, matrix_for
from route_optimizer.models import (
    LockType,
    Order,
    OrderStatus,
    Route,
    RouteStatus,
    RouteStop,
    User,
    Vehicle,
    s_to_time,
    time_to_s,
    utcnow,
)
from route_optimizer.optimizer import (
    ENGINES,
    CancelToken,
    ConstraintSet,
    DepotInfo,
    GeoPoint,
    OptimizationRequest,
    OptimizationResult,
    OrderInfo,
    RouteOptimizer,
    SolverConfig,
    VehicleInfo,
)
from route_optimizer.repositories import DepotRepository, DriverRepository, OrderRepository, RouteRepository, VehicleRepository
from route_optimizer.services.errors import Conflict, NotFound, ServiceError


@dataclass
class CapacityCheck:
    """Figure 5.1: 'Check fleet capacity against total demand'."""

    orders: int
    total_demand: float
    total_capacity: float
    unresolved: int

    @property
    def sufficient(self) -> bool:
        """True when total demand fits total capacity."""
        return self.total_demand <= self.total_capacity


@dataclass
class PlanSummary:
    day: date
    engine: str
    route_ids: list[int]
    stops_served: int
    unassigned: dict[str, str]  # reference -> reason
    total_distance_km: float
    total_duration_min: int
    vehicles_used: int
    runtime_s: float
    travel_estimated: bool
    improvement_pct: float | None
    stats: dict = field(default_factory=dict)


def plan_status(routes: list[Route]) -> str:
    """Status of a day's plan, from its routes."""
    if not routes:
        return "NONE"
    states = {r.status for r in routes}
    for s in (RouteStatus.DRAFT, RouteStatus.APPROVED):
        if s in states:
            return s.value
    if states == {RouteStatus.COMPLETED}:
        return "COMPLETED"
    return "DISPATCHED"


class RoutePlanningService:
    def __init__(self, session: Session, settings: Settings):
        """Bind repositories to the session."""
        self.s = session
        self.settings = settings
        self.routes = RouteRepository(session)
        self.orders = OrderRepository(session)
        self.vehicles = VehicleRepository(session)
        self.drivers = DriverRepository(session)
        self.depots = DepotRepository(session)

    # ------------------------------------------------------------ inputs
    def _depot(self):
        """The depot, or a clear error if none is configured."""
        depot = self.depots.find_default()
        if depot is None:
            raise ServiceError("No depot is configured. An administrator must add the depot first.")
        return depot

    def plannable_orders(self, d: date) -> list[Order]:
        """Pending orders plus orders on the day's draft routes."""
        out = [o for o in self.orders.find_by_date(d) if o.status in (OrderStatus.PENDING, OrderStatus.PLANNED)]
        return [o for o in out if o.status == OrderStatus.PENDING or (o.route_stop and o.route_stop.route.status == RouteStatus.DRAFT)]

    def capacity_check(self, d: date, vehicle_ids: list[int] | None = None) -> CapacityCheck:
        """Total demand vs selected fleet capacity (Figure 5.1)."""
        orders = self.plannable_orders(d)
        resolved = [o for o in orders if o.customer.is_resolved]
        vehicles = self._vehicles(d, vehicle_ids)
        return CapacityCheck(
            orders=len(resolved),
            total_demand=round(sum(o.demand for o in resolved), 1),
            total_capacity=round(sum(v.capacity for v in vehicles), 1),
            unresolved=len(orders) - len(resolved),
        )

    def _vehicles(self, d: date, vehicle_ids: list[int] | None) -> list[Vehicle]:
        """Available vehicles for the day, limited to the selected ids."""
        available = self.vehicles.find_available(d)
        if vehicle_ids:
            wanted = set(vehicle_ids)
            available = [v for v in available if v.id in wanted]
        return available

    def _assert_editable_plan(self, d: date) -> list[Route]:
        """Refuse when part of the plan is already approved or dispatched (BR-1)."""
        routes = self.routes.find_by_date(d)
        frozen = [r for r in routes if r.status != RouteStatus.DRAFT]
        if frozen:
            raise Conflict(
                f"The plan for {d.isoformat()} is already {plan_status(routes).lower()}. "
                "Only a draft plan can be optimised or adjusted (BR-1)."
            )
        return routes

    def build_request(
        self, d: date, vehicle_ids: list[int] | None, time_limit_s: int
    ) -> tuple[OptimizationRequest, dict[str, Order], dict[str, Vehicle]]:
        """Convert stored orders/vehicles/depot (+ locks) into an OptimizationRequest."""
        depot = self._depot()
        drafts = self._assert_editable_plan(d)
        orders = [o for o in self.plannable_orders(d) if o.customer.is_resolved]  # REQ-5, BR-5
        if not orders:
            raise ServiceError(f"There are no resolved pending orders for {d.isoformat()}.")
        vehicles = self._vehicles(d, vehicle_ids)
        # Locked stops keep their vehicle even if it was not ticked (REQ-26).
        locked_vehicle_ids = {
            o.route_stop.route.vehicle_id for o in orders if o.route_stop and o.route_stop.lock != LockType.NONE
        }
        for vid in locked_vehicle_ids - {v.id for v in vehicles}:
            v = self.vehicles.find_by_id(vid)
            if v is not None and v.is_available():
                vehicles.append(v)
        usable = {v.id for v in vehicles}
        # A lock on a vehicle that is now unavailable cannot be honoured: release it
        # (the stop becomes a normal order) rather than blocking every re-optimisation.
        for o in orders:
            st = o.route_stop
            if st is not None and st.lock != LockType.NONE and st.route.vehicle_id not in usable:
                st.lock = LockType.NONE
        if not vehicles:
            raise ServiceError("No available vehicles were selected.")

        infos = []
        for o in orders:
            lv = lp = None
            stop = o.route_stop
            if stop is not None and stop.lock != LockType.NONE:
                lv = str(stop.route.vehicle_id)
                if stop.lock == LockType.POSITION:
                    lp = stop.sequence_no
            infos.append(
                OrderInfo(
                    id=str(o.id),
                    location=GeoPoint(o.customer.latitude, o.customer.longitude),
                    # The solver works in whole units: round demand UP and capacity
                    # DOWN, so rounding can never let a vehicle be overloaded.
                    demand=int(math.ceil(o.demand)),  # never under-count load
                    service_s=o.service_duration * 60,
                    window_start=time_to_s(o.window_start),
                    window_end=time_to_s(o.window_end),
                    priority=o.priority,
                    locked_vehicle=lv,
                    locked_position=lp,
                    label=o.reference,
                )
            )
        initial = {}
        if locked_vehicle_ids:
            for r in drafts:
                initial[str(r.vehicle_id)] = [str(s.order_id) for s in r.stops]
        req = OptimizationRequest(
            depot=DepotInfo(
                id=str(depot.id),
                location=GeoPoint(depot.latitude, depot.longitude),
                open_s=time_to_s(depot.open_time),
                close_s=time_to_s(depot.close_time),
            ),
            orders=infos,
            vehicles=[
                VehicleInfo(
                    id=str(v.id), capacity=int(math.floor(v.capacity)), max_shift_s=v.max_shift_duration * 60, label=v.reg_number
                )
                for v in vehicles
            ],
            plan_date=d,
            time_limit_sec=time_limit_s,
            initial_routes=initial,
        )
        errors = req.validate()
        if errors:
            raise ServiceError("Cannot optimise: " + "; ".join(errors))
        return req, {str(o.id): o for o in orders}, {str(v.id): v for v in vehicles}

    # ------------------------------------------------------------ 4.3 optimisation
    def plan_day(
        self,
        d: date,
        engine: str = "ortools",
        time_limit_s: int | None = None,
        vehicle_ids: list[int] | None = None,
        driver_for_vehicle: dict[int, int] | None = None,
        user: User | None = None,
        cancel: CancelToken | None = None,
        on_progress=None,
    ) -> PlanSummary | None:
        """Optimise the day and save it as a draft plan. Returns None if the
        run was cancelled; the previous draft is then left untouched."""
        if engine not in ENGINES:
            raise ServiceError(f"Unknown engine '{engine}'.")
        limit = time_limit_s or self.settings.default_time_limit_s
        if not self.settings.min_time_limit_s <= limit <= self.settings.max_time_limit_s:
            raise ServiceError(
                f"The time budget must be between {self.settings.min_time_limit_s} and {self.settings.max_time_limit_s} seconds."
            )
        self._check_driver_pairs(d, driver_for_vehicle or {})
        req, by_id, veh_by_id = self.build_request(d, vehicle_ids, limit)
        matrix = matrix_for(self.settings, d, req.points())
        optimizer = RouteOptimizer(SolverConfig.for_engine(engine, limit), make_builder(self.settings))
        result = optimizer.solve(req, matrix=matrix, cancel=cancel, on_progress=on_progress)
        if result.cancelled:
            return None
        if not result.feasible:
            raise ServiceError(
                "The optimiser returned a plan that failed the feasibility check: "
                + "; ".join(v.detail for v in result.violations[:3])
            )
        return self.save_plan(d, result, by_id, veh_by_id, engine, driver_for_vehicle or {}, user)

    def _check_driver_pairs(self, d: date, pairs: dict[int, int]) -> None:
        """REQ-10: at most one driver per vehicle and one vehicle per driver."""
        drivers = [x for x in pairs.values() if x]
        if len(drivers) != len(set(drivers)):
            raise ServiceError("The same driver is paired with more than one vehicle.")
        for drv in drivers:
            driver = self.drivers.find_by_id(drv)
            if driver is None or not driver.is_available():
                raise ServiceError("A selected driver is not available.")

    def save_plan(
        self,
        d: date,
        result: OptimizationResult,
        by_id: dict[str, Order],
        veh_by_id: dict[str, Vehicle],
        engine: str,
        driver_for_vehicle: dict[int, int],
        user: User | None,
    ) -> PlanSummary:
        """Replace the draft with the new routes, keep locks, record unassigned reasons."""
        # Replace the previous draft atomically: delete its routes (stops
        # cascade), put their orders back to PENDING, then insert the new ones.
        # Locks set by the dispatcher are carried over to the new stops.
        # The run may have taken a minute: re-check that the plan is still a
        # draft and keep only orders that are still plannable for this date.
        if any(r.status != RouteStatus.DRAFT for r in self.routes.find_by_date(d)):
            raise Conflict("The plan was approved or dispatched while optimising; the result was discarded.")
        for oid, order in list(by_id.items()):
            self.s.refresh(order)
            still = order.order_date == d and order.customer.is_resolved and (
                order.status == OrderStatus.PENDING
                or (order.status == OrderStatus.PLANNED and order.route_stop is not None and order.route_stop.route.status == RouteStatus.DRAFT)
            )
            if not still:
                by_id.pop(oid)
        old_locks = {}
        for r in self.routes.find_by_date(d, RouteStatus.DRAFT):
            for s in r.stops:
                old_locks[s.order_id] = s.lock
                if s.order.status == OrderStatus.PLANNED:
                    s.order.status = OrderStatus.PENDING
            self.s.delete(r)
        self.s.flush()

        route_ids = []
        for planned in result.routes:
            vehicle = veh_by_id[planned.vehicle_id]
            route = Route(
                vehicle_id=vehicle.id,
                route_date=d,
                driver_id=driver_for_vehicle.get(vehicle.id) or None,
                planned_by_user_id=user.id if user else None,
                status=RouteStatus.DRAFT,
                engine=engine,
                solver_runtime_s=result.runtime_s,
                travel_estimated=result.travel_source not in ("osrm", "ors"),
            )
            route.vehicle = vehicle
            for oid in planned.order_ids:
                order = by_id.get(oid)
                if order is None:  # changed or cancelled while the solver ran
                    continue
                order.status = OrderStatus.PLANNED
                order.unassigned_reason = ""
                route.add_stop(
                    RouteStop(
                        order=order,
                        lock=old_locks.get(order.id, LockType.NONE),
                        est_arrival_time=s_to_time(0),
                        est_service_start=s_to_time(0),
                        est_departure_time=s_to_time(0),
                        eta=s_to_time(0),
                    )
                )
            if not route.stops:
                continue  # every order of this route changed meanwhile
            self.routes.save_with_stops(route)
            route_ids.append(route.id)
        unassigned = {}
        for oid, reason in result.unassigned.items():
            if oid in by_id:
                by_id[oid].unassigned_reason = reason[:255]
                unassigned[by_id[oid].reference] = reason
        self.s.flush()
        for rid in route_ids:
            self.recompute_route(self.routes.find_full(rid))
        self.s.commit()
        audit.record(
            "plan_optimised",
            user.email if user else None,
            date=d.isoformat(),
            engine=engine,
            routes=len(route_ids),
            unassigned=len(unassigned),
            distance_km=round(result.total_distance / 1000, 2),
        )
        return PlanSummary(
            day=d,
            engine=engine,
            route_ids=route_ids,
            stops_served=result.stops_served,
            unassigned=unassigned,
            total_distance_km=round(result.total_distance / 1000, 2),
            total_duration_min=result.total_duration // 60,
            vehicles_used=result.vehicles_used,
            runtime_s=result.runtime_s,
            travel_estimated=result.travel_source not in ("osrm", "ors"),
            improvement_pct=result.improvement_pct,
            stats=_jsonable(result.stats),
        )

    def replan(self, route_id: int, time_limit_s: int = 10) -> Route:
        """Re-sequence one draft route on its own vehicle (Class Diagram 3)."""
        route = self._draft_route(route_id)
        d = route.route_date
        orders = {str(s.order_id): s.order for s in route.stops}
        req, _, _ = self.build_request(d, [route.vehicle_id], time_limit_s)
        keep = [o for o in req.orders if o.id in orders]
        sub = OptimizationRequest(depot=req.depot, orders=keep, vehicles=[v for v in req.vehicles if v.id == str(route.vehicle_id)],
                                  plan_date=d, time_limit_sec=time_limit_s,
                                  initial_routes={str(route.vehicle_id): [str(s.order_id) for s in route.stops]})
        matrix = matrix_for(self.settings, d, sub.points())
        result = RouteOptimizer(SolverConfig.for_engine("native", time_limit_s), make_builder(self.settings)).solve(sub, matrix=matrix)
        if result.unassigned or not result.routes:
            raise ServiceError("Re-sequencing could not keep every stop feasible; the route is unchanged.")
        new_order = result.routes[0].order_ids
        by_order = {str(s.order_id): s for s in route.stops}
        for i, oid in enumerate(new_order, start=1):
            by_order[oid].sequence_no = i
        self.s.flush()
        self.s.expire(route, ["stops"])
        self.recompute_route(route)
        self.s.commit()
        return route

    # ------------------------------------------------------------ schedules
    def _constraints_for(self, route: Route) -> tuple[ConstraintSet, list[RouteStop]]:
        """ConstraintSet for one stored route in its current order."""
        depot = self._depot()
        stops = sorted(route.stops, key=lambda s: s.sequence_no)
        v = route.vehicle
        req = OptimizationRequest(
            depot=DepotInfo("depot", GeoPoint(depot.latitude, depot.longitude), time_to_s(depot.open_time), time_to_s(depot.close_time)),
            orders=[
                OrderInfo(
                    id=str(s.order_id),
                    location=GeoPoint(s.order.customer.latitude, s.order.customer.longitude),
                    demand=int(math.ceil(s.order.demand)),
                    service_s=s.order.service_duration * 60,
                    window_start=time_to_s(s.order.window_start),
                    window_end=time_to_s(s.order.window_end),
                    locked_vehicle="v" if s.lock != LockType.NONE else None,
                    locked_position=s.sequence_no if s.lock == LockType.POSITION else None,
                    label=s.order.reference,
                )
                for s in stops
            ],
            vehicles=[VehicleInfo("v", int(math.floor(v.capacity)), v.max_shift_duration * 60, label=v.reg_number)],
        )
        matrix = matrix_for(self.settings, route.route_date, req.points())
        return ConstraintSet(req, matrix), stops

    def recompute_route(self, route: Route) -> list[str]:
        """Recompute ETAs, loads and totals (REQ-23, REQ-24). Returns the
        route's constraint violations as warnings (REQ-25)."""
        route.resequence()
        if not route.stops:
            return []
        cs, stops = self._constraints_for(route)
        sched = cs.schedule(list(range(1, len(stops) + 1)), 0)
        for s, t in zip(stops, sched.stops, strict=True):
            s.est_arrival_time = s_to_time(t.arrival)
            s.est_service_start = s_to_time(t.start)
            s.est_departure_time = s_to_time(t.departure)
            s.wait_minutes = t.wait // 60
            s.distance_from_prev = round(t.distance_from_prev / 1000, 2)
            s.load_after = round(sum(x.order.demand for x in stops[stops.index(s) + 1:]), 2)
            if s.is_open:
                s.eta = s_to_time(t.arrival)
        route.total_distance = round(sched.distance / 1000, 2)
        route.total_duration = sched.duration // 60
        route.depart_time = s_to_time(sched.depart_depot)
        route.return_time = s_to_time(sched.return_depot)
        route.eta_return = route.return_time
        route.travel_estimated = cs.m.estimated
        route.compute_totals()
        return cs.violations(list(range(1, len(stops) + 1)), 0)

    def route_violations(self, route: Route) -> list[str]:
        """Plain-language violations of a stored route (REQ-25)."""
        if not route.stops:
            return []
        cs, stops = self._constraints_for(route)
        return cs.violations(list(range(1, len(stops) + 1)), 0)

    # ------------------------------------------------------------ 4.4 adjustments
    def _draft_route(self, route_id: int) -> Route:
        """Route that may still be adjusted, or Conflict."""
        route = self.routes.find_full(route_id)
        if route is None:
            raise NotFound("Route not found.")
        if route.status != RouteStatus.DRAFT:
            raise Conflict("Only a draft plan can be adjusted (BR-1).")
        return route

    def _draft_stop(self, stop_id: int) -> RouteStop:
        """Stop on a draft route, or Conflict."""
        stop = self.s.get(RouteStop, stop_id)
        if stop is None:
            raise NotFound("Stop not found.")
        if stop.route.status != RouteStatus.DRAFT:
            raise Conflict("Only a draft plan can be adjusted (BR-1).")
        return stop

    def _finish(self, *routes: Route) -> dict[int, list[str]]:
        """Delete empty routes, recompute the others and commit."""
        warnings = {}
        for r in {r.id: r for r in routes if r is not None}.values():
            if not r.stops:  # ERD: a route contains at least one stop
                self.s.delete(r)
                continue
            warnings[r.id] = self.recompute_route(r)
        self.s.commit()
        return warnings

    def move_stop(self, stop_id: int, target_route_id: int, position: int | None = None) -> dict[int, list[str]]:
        """Move a stop to another route or position (REQ-24); warns, never blocks (REQ-25)."""
        stop = self._draft_stop(stop_id)
        source = stop.route
        target = self._draft_route(target_route_id)
        if target.route_date != source.route_date:
            raise ServiceError("Stops can only move between routes of the same plan.")
        if stop.lock != LockType.NONE and target.id != source.id:
            raise Conflict("This stop is locked. Unlock it before moving it to another vehicle.")
        if stop.lock == LockType.POSITION:
            raise Conflict("This stop is locked to its position. Unlock it before moving it.")
        ordered = [s for s in sorted(target.stops, key=lambda s: s.sequence_no) if s.id != stop.id]
        pos = len(ordered) if position is None else max(0, min(len(ordered), position - 1))
        if target.id != source.id:
            source.stops.remove(stop)
            target.stops.append(stop)
        ordered.insert(pos, stop)
        for i, s in enumerate(ordered, start=1):
            s.sequence_no = i
        self.s.flush()
        return self._finish(source, target)

    def shift_stop(self, stop_id: int, delta: int) -> dict[int, list[str]]:
        """Move a stop one place earlier (-1) or later (+1)."""
        stop = self._draft_stop(stop_id)
        return self.move_stop(stop_id, stop.route_id, stop.sequence_no + delta)

    def unassign_stop(self, stop_id: int) -> dict[int, list[str]]:
        """Remove a stop from the plan; the order becomes pending."""
        stop = self._draft_stop(stop_id)
        route = stop.route
        stop.order.status = OrderStatus.PENDING
        stop.order.unassigned_reason = "Removed from the plan by the dispatcher"
        route.stops.remove(stop)
        self.s.delete(stop)
        self.s.flush()
        return self._finish(route)

    def assign_order(self, order_id: int, route_id: int) -> dict[int, list[str]]:
        """Put an unassigned order on a draft route at its cheapest position."""
        order = self.orders.find_by_id(order_id)
        if order is None:
            raise NotFound("Order not found.")
        if order.status != OrderStatus.PENDING or order.route_stop is not None:
            raise Conflict("Only an unassigned pending order can be added to a route.")
        if not order.customer.is_resolved:
            raise ServiceError("This stop has no coordinates yet (REQ-5).")
        route = self._draft_route(route_id)
        if order.order_date != route.route_date:
            raise ServiceError("The order is for a different date.")
        zero = s_to_time(0)
        stop = RouteStop(order=order, est_arrival_time=zero, est_service_start=zero, est_departure_time=zero, eta=zero)
        route.add_stop(stop)
        order.status = OrderStatus.PLANNED
        order.unassigned_reason = ""
        self.s.flush()
        # cheapest position by distance
        cs, stops = self._constraints_for(route)
        n = len(stops)
        others = [k for k in range(1, n + 1) if stops[k - 1] is not stop]
        me = stops.index(stop) + 1
        best = min(range(n), key=lambda p: cs.m.route_distance(others[:p] + [me] + others[p:]))
        return self.move_stop(stop.id, route.id, best + 1)

    def set_lock(self, stop_id: int, lock: LockType) -> RouteStop:
        """Set NONE / VEHICLE / POSITION lock on a stop (REQ-26)."""
        stop = self._draft_stop(stop_id)
        stop.lock = lock
        self.s.commit()
        return stop

    # ------------------------------------------------------------ approval (REQ-27)
    def approve(self, d: date, user: User) -> list[Route]:
        """Approve the whole draft if no route has violations (REQ-27)."""
        routes = self.routes.find_by_date(d)
        drafts = [r for r in routes if r.status == RouteStatus.DRAFT]
        if not drafts:
            raise Conflict("There is no draft plan for this date.")
        if len(drafts) != len(routes):
            raise Conflict("Part of this plan is already approved or dispatched.")
        problems = []
        for r in drafts:
            if not r.stops:
                problems.append(f"{r.code}: route has no stops")
                continue
            for msg in self.recompute_route(r):
                problems.append(f"{r.code}: {msg}")
        if problems:
            self.s.commit()
            raise ServiceError("The plan cannot be approved while it has violations: " + " | ".join(problems))
        now = utcnow()
        for r in drafts:
            r.status = RouteStatus.APPROVED
            r.approved_by_user_id = user.id
            r.approved_at = now
        self.s.commit()
        audit.record("plan_approved", user.email, date=d.isoformat(), routes=len(drafts))
        return drafts

    def discard_draft(self, d: date) -> int:
        """Delete a fully-draft plan; its orders become pending."""
        drafts = self.routes.find_by_date(d, RouteStatus.DRAFT)
        if len(drafts) != len(self.routes.find_by_date(d)):
            raise Conflict("Only a plan that is entirely draft can be discarded.")
        for r in drafts:
            for s in r.stops:
                s.order.status = OrderStatus.PENDING
            self.s.delete(r)
        self.s.commit()
        return len(drafts)


def _jsonable(obj):
    """Make solver statistics JSON-safe."""
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (int, float, str, bool)) or obj is None:
        return obj
    return str(obj)
