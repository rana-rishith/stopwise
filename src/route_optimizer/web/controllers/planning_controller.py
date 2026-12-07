"""PlanningController (Class Diagram 3) - SRS 4.3 and 4.4, Figure 5.1.

Keywords and short forms used in this file
------------------------------------------
Leaflet    : open-source JavaScript map library used for the plan map
JSON       : JavaScript Object Notation - the API's data format
lock       : dispatcher's pin of a stop to a vehicle or to a position, honoured on re-optimisation
             (REQ-26)
PRG        : post/redirect/get - after a form post, redirect so a refresh does not resubmit
Maps URLs  : Google's free deep links that open Google Maps directions without an API key
controller : web route handler: reads the request, calls a service, renders or redirects
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from route_optimizer.models import LockType, RoleType, User
from route_optimizer.optimizer import ENGINES
from route_optimizer.repositories import DepotRepository, DriverRepository, OrderRepository, RouteRepository, VehicleRepository
from route_optimizer.services import DispatchService, RoutePlanningService, ServiceError, plan_status
from route_optimizer.web.controllers._common import attempt, back, day_param, opt_int
from route_optimizer.web.deps import flash, get_db, page_user, render, requires

router = APIRouter(include_in_schema=False)

# Distinct but print-friendly route colours; routes are also labelled R1, R2...
# so identity never depends on colour alone (QUA-8).
# Route identity colours on the map. Deliberately no green, red or orange:
# those three are reserved for status (success, failure, in progress).
ROUTE_COLOURS = ["#1a73e8", "#9334e6", "#12b5cb", "#e52592", "#3949ab", "#795548", "#5f6368", "#00838f", "#ab47bc", "#283593"]


def map_payload(depot, routes, extra_points=None) -> str:
    """JSON (JavaScript Object Notation) for the Leaflet map: depot, routes, numbered stops, colours."""
    data = {
        "depot": {"lat": depot.latitude, "lng": depot.longitude, "name": depot.name} if depot else None,
        "routes": [
            {
                "id": r.id,
                "label": f"R{i}",
                "code": r.code,
                "colour": ROUTE_COLOURS[(i - 1) % len(ROUTE_COLOURS)],
                "stops": [
                    {
                        "seq": s.sequence_no,
                        "lat": s.order.customer.latitude,
                        "lng": s.order.customer.longitude,
                        "ref": s.order.reference,
                        "name": s.order.customer.name,
                        "status": s.status.value,
                        "id": s.id,
                    }
                    for s in r.stops
                ],
            }
            for i, r in enumerate(routes, start=1)
        ],
        "extra": extra_points or [],
    }
    return json.dumps(data)


@router.get("/plan")
def plan_builder(request: Request, date: str | None = None, user: User = Depends(requires("plan.view")), db: Session = Depends(get_db)):
    """Plan builder (Figure 5.1): orders, vehicle/driver pairing, capacity check, engine choice."""
    settings = request.app.state.settings
    d = day_param(request, date)
    planner = RoutePlanningService(db, settings)
    routes = RouteRepository(db).find_by_date(d)
    current = {r.vehicle_id: r.driver_id for r in routes}
    return render(
        request,
        "plan/builder.html",
        day=d,
        status=plan_status(routes),
        orders=planner.plannable_orders(d),
        vehicles=VehicleRepository(db).find_available(d),
        drivers=DriverRepository(db).find_available(),
        current=current,
        capacity=planner.capacity_check(d),
        engines=ENGINES,
        jobs=[j for j in request.app.state.jobs.jobs.values() if j.day == d and j.state == "running"],
    )


@router.post("/plan/optimise")
async def start_optimise(request: Request, user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)):
    """Validate the builder form and start a background optimisation job."""
    form = await request.form()
    settings = request.app.state.settings
    d = day_param(request, form.get("date"))
    try:
        vehicle_ids = [int(v) for v in form.getlist("vehicle_id")]
        if not vehicle_ids:
            raise ServiceError("Select at least one vehicle.")
        pairs = {}
        for vid in vehicle_ids:
            drv = opt_int(form.get(f"driver_{vid}"))
            if drv:
                pairs[vid] = drv
        engine = form.get("engine") or "ortools"
        limit = opt_int(form.get("time_limit")) or settings.default_time_limit_s
        if not settings.min_time_limit_s <= limit <= settings.max_time_limit_s:
            raise ServiceError(f"Time budget must be {settings.min_time_limit_s}-{settings.max_time_limit_s} seconds.")
        RoutePlanningService(db, settings)._check_driver_pairs(d, pairs)
        job = request.app.state.jobs.start(d, engine, limit, vehicle_ids, pairs, user)
    except ServiceError as exc:
        flash(request, exc.message, "error")
        return back(f"/plan?date={d.isoformat()}")
    return back(f"/plan/jobs/{job.id}")


@router.get("/plan/jobs/{job_id}")
def job_page(request: Request, job_id: str, user: User = Depends(requires("plan.view"))):
    """Progress page for a running optimisation (REQ-18)."""
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise ServiceError("That optimisation run is no longer available.")
    return render(request, "plan/job.html", job=job.public())


@router.post("/plan/jobs/{job_id}/cancel")
def cancel_job(request: Request, job_id: str, user: User = Depends(requires("plan.edit"))):
    """Cancel a running optimisation from a plain form post (REQ-21)."""
    job = request.app.state.jobs.cancel(job_id)
    if job is None:
        raise ServiceError("That optimisation run is no longer available.")
    return back(f"/plan/jobs/{job_id}")


@router.get("/plan/review")
def review(request: Request, date: str | None = None, user: User = Depends(requires("plan.view")), db: Session = Depends(get_db)):
    """Plan review: map + route tables + warnings + unassigned orders (REQ-22..27)."""
    settings = request.app.state.settings
    d = day_param(request, date)
    planner = RoutePlanningService(db, settings)
    routes = RouteRepository(db).find_by_date(d)
    depot = DepotRepository(db).find_default()
    warnings = {r.id: planner.route_violations(r) for r in routes}
    unassigned = OrderRepository(db).find_unassigned(d)
    totals = {
        "distance": round(sum(r.total_distance for r in routes), 2),
        "duration": sum(r.total_duration for r in routes),
        "stops": sum(len(r.stops) for r in routes),
        "load": round(sum(r.total_load for r in routes), 1),
    }
    return render(
        request,
        "plan/review.html",
        day=d,
        routes=routes,
        status=plan_status(routes),
        warnings=warnings,
        unassigned=unassigned,
        drivers=DriverRepository(db).find_available(),
        depot=depot,
        totals=totals,
        colours=ROUTE_COLOURS,
        map_json=map_payload(depot, routes),
        locks=list(LockType),
    )


def _review_url(request: Request, db: Session, stop_id: int | None = None, route_id: int | None = None) -> str:
    """URL of the review page anchored at the affected route."""
    from route_optimizer.models import Route, RouteStop

    if stop_id:
        s = db.get(RouteStop, stop_id)
        if s is not None:
            return f"/plan/review?date={s.route.route_date.isoformat()}#route-{s.route_id}"
    if route_id:
        r = db.get(Route, route_id)
        if r is not None:
            return f"/plan/review?date={r.route_date.isoformat()}#route-{r.id}"
    return "/plan/review"


def _warn(request: Request, warnings: dict[int, list[str]]) -> str:
    """Flash every constraint warning and return a one-line summary (REQ-25)."""
    n = sum(len(w) for w in warnings.values())
    if n:
        for msgs in warnings.values():
            for m in msgs:
                flash(request, m, "warn")
        return f"Change saved with {n} constraint warning(s) (REQ-25)."
    return "Change saved; all routes remain feasible."


@router.post("/plan/stops/{stop_id}/move")
def move_stop(
    request: Request, stop_id: int, route_id: int = Form(...), position: str = Form(""),
    user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db),
):
    """Move a stop to another route/position."""
    url = _review_url(request, db, stop_id)
    svc = RoutePlanningService(db, request.app.state.settings)
    return attempt(request, lambda: svc.move_stop(stop_id, route_id, opt_int(position)), lambda w: _warn(request, w), ok_url=url)


@router.post("/plan/stops/{stop_id}/shift")
def shift_stop(
    request: Request, stop_id: int, delta: int = Form(...), user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)
):
    """Move a stop one place earlier or later on its route."""
    url = _review_url(request, db, stop_id)
    svc = RoutePlanningService(db, request.app.state.settings)
    return attempt(request, lambda: svc.shift_stop(stop_id, max(-1, min(1, delta))), lambda w: _warn(request, w), ok_url=url)


@router.post("/plan/stops/{stop_id}/unassign")
def unassign_stop(request: Request, stop_id: int, user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)):
    """Take a stop off the plan; its order becomes pending."""
    url = _review_url(request, db, stop_id)
    svc = RoutePlanningService(db, request.app.state.settings)
    return attempt(request, lambda: svc.unassign_stop(stop_id), lambda w: _warn(request, w), ok_url=url.split("#")[0] + "#unassigned")


@router.post("/plan/stops/{stop_id}/lock")
def lock_stop(
    request: Request, stop_id: int, lock: str = Form("NONE"), user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)
):
    """Lock a stop to its vehicle or its position for re-optimisation (REQ-26)."""
    url = _review_url(request, db, stop_id)
    svc = RoutePlanningService(db, request.app.state.settings)
    value = LockType(lock) if lock in LockType.__members__ else LockType.NONE
    return attempt(request, lambda: svc.set_lock(stop_id, value), "Lock updated. It applies when the plan is re-optimised.", ok_url=url)


@router.post("/plan/orders/{order_id}/assign")
def assign_order(
    request: Request, order_id: int, route_id: int = Form(...), user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)
):
    """Put an unassigned order on a chosen route."""
    url = _review_url(request, db, route_id=route_id)
    svc = RoutePlanningService(db, request.app.state.settings)
    return attempt(request, lambda: svc.assign_order(order_id, route_id), lambda w: _warn(request, w), ok_url=url)


@router.post("/plan/routes/{route_id}/replan")
def replan_route(request: Request, route_id: int, user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)):
    """Re-sequence one route on its own vehicle."""
    url = _review_url(request, db, route_id=route_id)
    svc = RoutePlanningService(db, request.app.state.settings)
    return attempt(request, lambda: svc.replan(route_id), "Route re-sequenced.", ok_url=url)


@router.post("/plan/routes/{route_id}/driver")
def set_driver(
    request: Request, route_id: int, driver_id: str = Form(""), user: User = Depends(requires("drivers.assign")), db: Session = Depends(get_db)
):
    """Pair a driver with a route before dispatch (REQ-10)."""
    url = _review_url(request, db, route_id=route_id)
    svc = DispatchService(db, request.app.state.settings)
    return attempt(request, lambda: svc.assign(route_id, opt_int(driver_id)), "Driver updated.", ok_url=url)


@router.post("/plan/approve")
def approve(request: Request, date: str = Form(...), user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)):
    """Approve the draft plan (REQ-27)."""
    d = day_param(request, date)
    svc = RoutePlanningService(db, request.app.state.settings)

    def run():
        request.app.state.jobs.assert_idle(d)
        return svc.approve(d, user)

    return attempt(request, run, "Plan approved. Assign drivers if needed, then dispatch.", ok_url=f"/plan/review?date={d}")


@router.post("/plan/discard")
def discard(request: Request, date: str = Form(...), user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)):
    """Delete the draft plan; its orders become pending."""
    d = day_param(request, date)
    svc = RoutePlanningService(db, request.app.state.settings)

    def run():
        request.app.state.jobs.assert_idle(d)
        return svc.discard_draft(d)

    return attempt(request, run, "Draft discarded; its orders are pending again.", ok_url=f"/plan?date={d}")


@router.get("/routes/{route_id}")
def route_detail(request: Request, route_id: int, user: User = Depends(page_user), db: Session = Depends(get_db)):
    """One route: progress, map, Google Maps navigation legs, stop table."""
    settings = request.app.state.settings
    route = RouteRepository(db).find_full(route_id)
    ds = DispatchService(db, settings)
    if route is None or not ds.visible_to(route, user) or (user.role != RoleType.DRIVER and not _can_view(user)):
        raise ServiceError("Route not found.")
    depot = DepotRepository(db).find_default()
    return render(
        request,
        "plan/route.html",
        route=route,
        depot=depot,
        progress=ds.track_progress(route_id),
        warnings=RoutePlanningService(db, settings).route_violations(route),
        map_json=map_payload(depot, [route]),
        legs=route_legs_for(depot, route),
    )


def route_legs_for(depot, route):
    """Google Maps directions links for the stops still open (or all, if none are)."""
    from route_optimizer.integrations import google_maps as maps

    open_stops = [s for s in route.stops if s.is_open] or route.stops
    return maps.route_legs((depot.latitude, depot.longitude), [(s.order.customer.latitude, s.order.customer.longitude) for s in open_stops])


@router.get("/routes/{route_id}/sheet")
def route_sheet(request: Request, route_id: int, user: User = Depends(page_user), db: Session = Depends(get_db)):
    """Printable route sheet ("release route sheets", Figure 5.1)."""
    route = RouteRepository(db).find_full(route_id)
    if route is None or not DispatchService(db, request.app.state.settings).visible_to(route, user):
        raise ServiceError("Route not found.")
    depot = DepotRepository(db).find_default()
    return render(request, "plan/sheet.html", route=route, depot=depot)


def _can_view(user: User) -> bool:
    """True when the user may view plans."""
    from route_optimizer.web.deps import can

    return can(user, "plan.view")
