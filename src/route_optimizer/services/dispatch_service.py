"""DispatchService (Class Diagram 3) - SRS 4.5 Dispatch and Route Execution.

Figure 5.1 ends with "Dispatch routes to drivers" and "Notify drivers and
release route sheets"; Figure 5.3 is the driver's side, implemented by
``mark_arrived`` / ``mark_delivered`` / ``mark_failed`` below.

After every completed stop the ETAs of the remaining stops are recomputed
from the real completion time with the planner's own timing rule, so a
driver running late sees later ETAs and the dispatch board flags stops at
risk (REQ-43, REQ-44).

Keywords and short forms used in this file
------------------------------------------
ETA  : estimated time of arrival
POD  : proof of delivery - recipient name, signature, photos, GPS position
GPS  : Global Positioning System - here, the phone's latitude/longitude
UTC  : Coordinated Universal Time; all timestamps are stored in UTC
BR-n : business rule in the SRS
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from route_optimizer.core import audit
from route_optimizer.core.config import Settings
from route_optimizer.core.timeutil import local, seconds_of_day
from route_optimizer.models import OrderStatus, RoleType, Route, RouteStatus, RouteStop, StopStatus, User, s_to_time, utcnow
from route_optimizer.repositories import DriverRepository, RouteRepository, RouteStopRepository, VehicleRepository
from route_optimizer.services.errors import Conflict, Forbidden, NotFound, ServiceError
from route_optimizer.services.route_planning_service import RoutePlanningService


@dataclass
class RouteProgress:
    route: Route
    delivered: int
    failed: int
    remaining: int
    at_risk: list[RouteStop]
    next_stop: RouteStop | None


class DispatchService:
    def __init__(self, session: Session, settings: Settings):
        """Bind repositories to the session."""
        self.s = session
        self.settings = settings
        self.routes = RouteRepository(session)
        self.vehicles = VehicleRepository(session)
        self.drivers = DriverRepository(session)
        self.stops = RouteStopRepository(session)

    # --- Class Diagram 3 operations --------------------------------------
    def assign(self, route_id: int, driver_id: int | None) -> Route:
        """Assign a driver to a route of a not-yet-dispatched plan (REQ-10, BR-4)."""
        route = self._route(route_id)
        if route.status not in (RouteStatus.DRAFT, RouteStatus.APPROVED):
            raise Conflict("Drivers can only be changed before the plan is dispatched.")
        if driver_id:
            driver = self.drivers.find_by_id(driver_id)
            if driver is None:
                raise NotFound("Driver not found.")
            if not driver.is_available():
                raise ServiceError(f"{driver.name} is not available.")
            for other in self.routes.find_by_date(route.route_date):
                if other.id != route.id and other.driver_id == driver_id:
                    raise Conflict(f"{driver.name} already drives {other.code} on {route.route_date}.")
        route.driver_id = driver_id or None
        self.s.commit()
        return route

    def release(self, d: date, user: User) -> list[Route]:
        """Dispatch the approved plan for date ``d`` (REQ-28)."""
        routes = self.routes.find_by_date(d)
        if not routes:
            raise Conflict("There is no plan for this date.")
        if any(r.status != RouteStatus.APPROVED for r in routes):
            raise Conflict("Only an approved plan can be dispatched. Approve the whole plan first.")
        missing = [r.code for r in routes if r.driver_id is None]
        if missing:
            raise ServiceError("Assign a driver to every route before dispatching: " + ", ".join(missing))
        for r in routes:
            r.dispatch()
        self.s.commit()
        audit.record("plan_dispatched", user.email, date=d.isoformat(), routes=len(routes))
        return routes

    def recall(self, d: date, user: User) -> list[Route]:
        """REQ-36: undo dispatch while no stop on the plan is completed."""
        routes = self.routes.find_by_date(d)
        live = [r for r in routes if r.status in (RouteStatus.DISPATCHED, RouteStatus.IN_PROGRESS)]
        if not live or len(live) != len(routes):
            raise Conflict("Only a dispatched plan can be recalled.")
        done = [s for r in live for s in r.stops if s.status in (StopStatus.DELIVERED, StopStatus.FAILED)]
        if done:
            raise Conflict("A stop on this plan has already been completed, so it can no longer be recalled.")
        for r in live:
            r.status = RouteStatus.DRAFT
            r.dispatched_at = r.approved_at = None
            r.approved_by_user_id = None
            for s in r.stops:
                s.status = StopStatus.PENDING
                s.act_arrival_time = None
                s.order.status = OrderStatus.PLANNED
        self.s.commit()
        audit.record("plan_recalled", user.email, date=d.isoformat(), routes=len(live))
        return live

    def track_progress(self, route_id: int, now: datetime | None = None) -> RouteProgress:
        """Progress of one route."""
        route = self._route(route_id)
        return self._progress(route, now)

    def board(self, d: date, now: datetime | None = None) -> list[RouteProgress]:
        """REQ-43: every dispatched route with its counts and return ETA."""
        return [self._progress(r, now) for r in self.routes.find_by_date(d) if r.status != RouteStatus.DRAFT]

    def _progress(self, route: Route, now: datetime | None) -> RouteProgress:
        """Counts, at-risk stops and the next stop for a route at time 'now'."""
        now = now or utcnow()
        today = local(now, self.settings.timezone).date()
        if route.route_date == today:
            now_s = seconds_of_day(now, self.settings.timezone)
        elif route.route_date < today:
            now_s = 24 * 3600  # the day is over: every open stop is late
        else:
            now_s = None  # a future day: judge by the planned/live ETA alone
        live = route.status in (RouteStatus.DISPATCHED, RouteStatus.IN_PROGRESS)
        c = route.counts()
        at_risk = [s for s in route.stops if live and s.is_late(now_s)]
        nxt = next((s for s in route.stops if s.is_open), None)
        return RouteProgress(route, c["delivered"], c["failed"], c["remaining"], at_risk, nxt)

    # --- driver actions (Figure 5.3) --------------------------------------
    def _route(self, route_id: int) -> Route:
        """Route with everything loaded, or NotFound."""
        route = self.routes.find_full(route_id)
        if route is None:
            raise NotFound("Route not found.")
        return route

    def visible_to(self, route: Route, user: User) -> bool:
        """REQ-29 / REQ-53: drivers see only their own routes."""
        if user.role != RoleType.DRIVER:
            return True
        driver = self.drivers.find_by_user(user.id)
        return driver is not None and route.driver_id == driver.id and route.status in (
            RouteStatus.DISPATCHED,
            RouteStatus.IN_PROGRESS,
            RouteStatus.COMPLETED,
        )

    def _stop_for_action(self, stop_id: int, user: User) -> RouteStop:
        """Load a stop and check who may act on it and that it is still open."""
        stop = self.stops.find_full(stop_id)
        if stop is None:
            raise NotFound("Stop not found.")
        route = stop.route
        if user.role == RoleType.DRIVER:
            if not self.visible_to(route, user):
                audit.record("authorization_rejected", user.email, action="stop", stop=stop_id)
                raise Forbidden("This stop is not on your route.")
        elif user.role != RoleType.ADMINISTRATOR:  # BR-6
            audit.record("authorization_rejected", user.email, action="stop", stop=stop_id)
            raise Forbidden("Only the assigned driver or an administrator can record a stop.")
        if route.status not in (RouteStatus.DISPATCHED, RouteStatus.IN_PROGRESS):
            raise Conflict("This route is not active.")
        if not stop.is_open:
            raise Conflict(f"This stop is already {stop.status.value.lower()}; a completed stop cannot change (REQ-35).")
        return stop

    def _when(self, recorded_at: datetime | None) -> datetime:
        """Offline updates carry the device time they were recorded (REQ-34)."""
        now = utcnow()
        if recorded_at is None:
            return now
        if recorded_at.tzinfo is None:
            raise ServiceError("recorded_at must include a time zone.")
        if recorded_at > now + timedelta(minutes=5) or recorded_at < now - timedelta(days=2):
            raise ServiceError("recorded_at is outside the accepted range.")
        return recorded_at

    @staticmethod
    def _position(stop: RouteStop, user: User, lat: float | None, lng: float | None) -> None:
        """Record who acted and, if valid, the device position (REQ-32)."""
        stop.updated_by_user_id = user.id
        if lat is not None and lng is not None and -90 <= lat <= 90 and -180 <= lng <= 180:
            stop.position_lat, stop.position_lng = lat, lng

    def already_applied(self, stop_id: int, user: User, action: str, reason: str = "") -> RouteStop | None:
        """REQ-34: an offline update replayed after it was already applied (for
        example the response was lost) is answered as a success, not an error,
        so the phone can drop it without losing anything."""
        stop = self.stops.find_full(stop_id)
        if stop is None or (user.role == RoleType.DRIVER and not self.visible_to(stop.route, user)):
            return None
        done = {
            "arrived": stop.status in (StopStatus.ARRIVED, StopStatus.DELIVERED, StopStatus.FAILED),
            "delivered": stop.status == StopStatus.DELIVERED,
            "failed": stop.status == StopStatus.FAILED and stop.failure_reason == reason,
        }[action]
        return stop if done else None

    def mark_arrived(self, stop_id: int, user: User, lat=None, lng=None, recorded_at: datetime | None = None) -> RouteStop:
        """Driver reached the stop; the route becomes IN_PROGRESS."""
        stop = self._stop_for_action(stop_id, user)
        if stop.status == StopStatus.ARRIVED:
            raise Conflict("Arrival is already recorded.")
        stop.mark_arrived(self._when(recorded_at))
        self._position(stop, user, lat, lng)
        if stop.route.status == RouteStatus.DISPATCHED:
            stop.route.status = RouteStatus.IN_PROGRESS
        self.s.commit()
        return stop

    def mark_delivered(self, stop_id: int, user: User, lat=None, lng=None, recorded_at: datetime | None = None) -> RouteStop:
        """Driver delivered; update ETAs of the remaining stops."""
        stop = self._stop_for_action(stop_id, user)
        when = self._when(recorded_at)
        stop.mark_delivered(when)
        self._position(stop, user, lat, lng)
        self._after_stop(stop, when)
        self.s.commit()
        return stop

    def mark_failed(
        self, stop_id: int, user: User, reason: str, lat=None, lng=None, recorded_at: datetime | None = None
    ) -> RouteStop:
        """Delivery failed with a listed reason (REQ-33); update ETAs."""
        if reason not in self.settings.failure_reasons:  # REQ-33
            raise ServiceError("Choose a failure reason from the list.")
        stop = self._stop_for_action(stop_id, user)
        when = self._when(recorded_at)
        if stop.act_arrival_time is None:
            stop.act_arrival_time = when
        stop.status = StopStatus.FAILED
        stop.completed_at = when
        stop.failure_reason = reason
        stop.order.status = OrderStatus.FAILED
        self._position(stop, user, lat, lng)
        self._after_stop(stop, when)
        self.s.commit()
        return stop

    def _after_stop(self, stop: RouteStop, when: datetime) -> None:
        """Complete the route when nothing is open (REQ-35), else recompute ETAs."""
        route = stop.route
        if route.status == RouteStatus.DISPATCHED:
            route.status = RouteStatus.IN_PROGRESS
        done = [s for s in route.stops if s.completed_at is not None]
        # Updates can arrive out of order (offline replays): always work from the
        # most recently completed stop, never move ETAs backwards.
        latest = max(done, key=lambda s: _aware(s.completed_at)) if done else stop
        if not any(s.is_open for s in route.stops):  # REQ-35
            route.status = RouteStatus.COMPLETED
            route.completed_at = _aware(latest.completed_at) if latest.completed_at else when
            route.eta_return = None
            return
        self.recompute_etas(route, latest, seconds_of_day(_aware(latest.completed_at or when), self.settings.timezone))

    def recompute_etas(self, route: Route, from_stop: RouteStop | None, depart_s: int) -> None:
        """New ETAs for open stops, starting from where/when the driver is now."""
        planner = RoutePlanningService(self.s, self.settings)
        cs, stops = planner._constraints_for(route)
        node = {s.id: k + 1 for k, s in enumerate(stops)}
        open_stops = [s for s in stops if s.is_open]
        origin = node[from_stop.id] if from_stop is not None else 0
        # Start from the stop just completed (origin) at the real completion time
        # and re-run the planner's timing rule over the remaining stops.
        sched = cs.schedule_from(origin, depart_s, [node[s.id] for s in open_stops], 0, start_load=0)
        for s, t in zip(open_stops, sched.stops, strict=True):
            s.eta = s_to_time(t.arrival)
        route.eta_return = s_to_time(sched.return_depot)


def _aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; they are stored as UTC."""
    from datetime import timezone

    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
