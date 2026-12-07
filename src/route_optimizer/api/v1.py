"""Versioned REST interface (SRS 3.3, 3.4, QUA-5). OpenAPI at /api/v1/openapi.json.

Authentication: ``POST /api/v1/auth/token`` returns a bearer token for the
``Authorization`` header. The browser screens reuse their session cookie
instead and send ``X-CSRF-Token`` on writes.

Keywords and short forms used in this file
------------------------------------------
API          : application programming interface; here the versioned REST interface under /api/v1
REST         : Representational State Transfer - resource URLs with GET/POST and JSON bodies
JSON         : JavaScript Object Notation - the API's data format
CSV          : comma-separated values - spreadsheet import/export format
bearer token : signed token sent as 'Authorization: Bearer <token>' by API clients
CSRF         : cross-site request forgery; blocked with a per-session token on every form/API write
ETA          : estimated time of arrival
POD          : proof of delivery - recipient name, signature, photos, GPS position
REQ-n        : numbered functional requirement in the SRS
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from route_optimizer.core.timeutil import hhmm, now_utc, seconds_of_day
from route_optimizer.models import Order, OrderStatus, Route, RouteStop, User
from route_optimizer.repositories import OrderRepository, RouteRepository
from route_optimizer.services import (
    AuthService,
    DispatchService,
    NotFound,
    OrderInput,
    OrderService,
    PodService,
    ReportService,
    RoutePlanningService,
    ServiceError,
    plan_status,
)
from route_optimizer.web.deps import api_user, csrf_token, get_db, issue_token, permit, requires

router = APIRouter(prefix="/api/v1", tags=["v1"])


# ---------------------------------------------------------------- schemas
class TokenIn(BaseModel):
    email: str
    password: str


class OrderIn(BaseModel):
    reference: str = ""
    recipient_name: str
    address: str
    demand: float = Field(ge=0)
    service_duration: int = Field(ge=0, le=600)
    earliest: str = Field(description="HH:MM")
    latest: str = Field(description="HH:MM")
    order_date: date
    latitude: float | None = None
    longitude: float | None = None
    priority: int = 0
    notes: str = ""


class OptimiseIn(BaseModel):
    engine: str = "ortools"
    time_limit_s: int | None = None
    vehicle_ids: list[int] = []
    drivers: dict[int, int] = Field(default_factory=dict, description="vehicle id -> driver id")


class MoveIn(BaseModel):
    route_id: int
    position: int | None = None


class StatusIn(BaseModel):
    latitude: float | None = None
    longitude: float | None = None
    recorded_at: datetime | None = None
    reason: str = ""


# ---------------------------------------------------------------- serialisers
def order_json(o: Order) -> dict:
    """Serialise an Order for the REST (Representational State Transfer) API as a plain dict."""
    return {
        "id": o.id,
        "reference": o.reference,
        "date": o.order_date.isoformat(),
        "recipient": o.customer.name,
        "address": o.customer.address,
        "location": o.customer.get_location(),
        "geocode": o.customer.geocode_status.value,
        "demand": o.demand,
        "service_duration": o.service_duration,
        "window": [hhmm(o.window_start), hhmm(o.window_end)],
        "status": o.status.value,
        "unassigned_reason": o.unassigned_reason or None,
    }


def stop_json(s: RouteStop, now_s: int | None = None) -> dict:
    """Serialise a RouteStop, including its live ETA (estimated time of arrival) and at-risk flag."""
    return {
        "id": s.id,
        "sequence": s.sequence_no,
        "order": s.order.reference,
        "recipient": s.order.customer.name,
        "address": s.order.customer.address,
        "location": s.order.customer.get_location(),
        "window": [hhmm(s.order.window_start), hhmm(s.order.window_end)],
        "planned_arrival": hhmm(s.est_arrival_time),
        "eta": hhmm(s.eta),
        "status": s.status.value,
        "lock": s.lock.value,
        "at_risk": s.is_late(now_s),
        "pod": bool(s.pod),
    }


def route_json(r: Route, now_s: int | None = None) -> dict:
    """Serialise a Route with its totals, stop counts and stops."""
    return {
        "id": r.id,
        "code": r.code,
        "date": r.route_date.isoformat(),
        "status": r.status.value,
        "vehicle": r.vehicle.reg_number,
        "driver": r.driver.name if r.driver else None,
        "distance_km": r.total_distance,
        "duration_min": r.total_duration,
        "load": r.total_load,
        "depart": hhmm(r.depart_time),
        "return": hhmm(r.return_time),
        "eta_return": hhmm(r.eta_return),
        "travel_estimated": r.travel_estimated,
        "counts": r.counts(),
        "stops": [stop_json(s, now_s) for s in r.stops],
    }


def _now_s(request: Request) -> int:
    """Current time as seconds since local midnight in the configured time zone (BR-10)."""
    return seconds_of_day(now_utc(), request.app.state.settings.timezone)


# ---------------------------------------------------------------- auth
@router.post("/auth/token")
def token(body: TokenIn, request: Request, db: Session = Depends(get_db)):
    """POST /auth/token: exchange email + password for a bearer token (SRS 3.4)."""
    settings = request.app.state.settings
    user = AuthService(db, settings).authenticate(body.email, body.password)
    return {"access_token": issue_token(settings, user), "token_type": "bearer", "expires_in": settings.session_max_age_h * 3600}


@router.get("/me")
def me(request: Request, user: User = Depends(api_user)):
    """GET /me: who is signed in, plus the CSRF (cross-site request forgery) token for browser writes."""
    return {"id": user.id, "email": user.email, "name": user.full_name, "role": user.role.value, "csrf": csrf_token(request)}


# ---------------------------------------------------------------- orders (4.1)
@router.get("/orders")
def list_orders(order_date: date, status: OrderStatus | None = None, user: User = Depends(requires("orders.view", api=True)), db: Session = Depends(get_db)):
    """GET /orders: orders for one delivery date, optionally filtered by status."""
    return [order_json(o) for o in OrderRepository(db).find_by_date(order_date, status)]


@router.post("/orders", status_code=201)
def create_order(body: OrderIn, request: Request, user: User = Depends(requires("orders.edit", api=True)), db: Session = Depends(get_db)):
    """POST /orders: create one order (REQ-6)."""
    o = OrderService(db, request.app.state.settings).create_order(
        OrderInput(
            reference=body.reference, recipient_name=body.recipient_name, address=body.address, demand=body.demand,
            service_duration=body.service_duration, window_start=body.earliest, window_end=body.latest,
            order_date=body.order_date, latitude=body.latitude, longitude=body.longitude, priority=body.priority, notes=body.notes,
        )
    )
    return order_json(o)


@router.post("/orders/import")
async def import_orders(
    request: Request, file: UploadFile = File(...), order_date: date = Form(...),
    user: User = Depends(requires("orders.edit", api=True)), db: Session = Depends(get_db),
):
    """POST /orders/import: CSV (comma-separated values) import with a per-row report (REQ-1..3)."""
    raw = await file.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        raise ServiceError("The file is larger than 5 MB.")
    rep = OrderService(db, request.app.state.settings).import_csv(raw, order_date)
    return {"accepted": rep.accepted, "rejected": [{"line": ln, "reason": r} for ln, r in rep.rejected], "needs_geocoding": rep.needs_geocoding}


# ---------------------------------------------------------------- planning (4.3, 4.4)
@router.get("/plans/{plan_date}")
def get_plan(plan_date: date, request: Request, user: User = Depends(requires("plan.view", api=True)), db: Session = Depends(get_db)):
    """GET /plans/{date}: the day's routes, their warnings and the unassigned orders."""
    routes = RouteRepository(db).find_by_date(plan_date)
    planner = RoutePlanningService(db, request.app.state.settings)
    now_s = _now_s(request)
    return {
        "date": plan_date.isoformat(),
        "status": plan_status(routes),
        "routes": [dict(route_json(r, now_s), warnings=planner.route_violations(r)) for r in routes],
        "unassigned": [order_json(o) for o in OrderRepository(db).find_unassigned(plan_date)],
    }


@router.post("/plans/{plan_date}/optimise", status_code=202)
def optimise(plan_date: date, body: OptimiseIn, request: Request, user: User = Depends(requires("plan.edit", api=True)), db: Session = Depends(get_db)):
    """POST /plans/{date}/optimise: start a background optimisation job; returns 202 Accepted."""
    settings = request.app.state.settings
    limit = body.time_limit_s or settings.default_time_limit_s
    if not settings.min_time_limit_s <= limit <= settings.max_time_limit_s:
        raise ServiceError(f"time_limit_s must be {settings.min_time_limit_s}-{settings.max_time_limit_s}.")
    RoutePlanningService(db, settings)._check_driver_pairs(plan_date, body.drivers)
    job = request.app.state.jobs.start(plan_date, body.engine, limit, body.vehicle_ids or None, body.drivers, user)
    return job.public()


@router.get("/jobs/{job_id}")
def job_status(job_id: str, request: Request, user: User = Depends(requires("plan.view", api=True))):
    """GET /jobs/{id}: progress of an optimisation job (polled by the browser)."""
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise NotFound("Job not found.")
    return job.public()


@router.post("/jobs/{job_id}/cancel")
def job_cancel(job_id: str, request: Request, user: User = Depends(requires("plan.edit", api=True))):
    """POST /jobs/{id}/cancel: stop a running optimisation (REQ-21)."""
    job = request.app.state.jobs.cancel(job_id)
    if job is None:
        raise NotFound("Job not found.")
    return job.public()


@router.post("/stops/{stop_id}/move")
def move(stop_id: int, body: MoveIn, request: Request, user: User = Depends(requires("plan.edit", api=True)), db: Session = Depends(get_db)):
    """POST /stops/{id}/move: manual adjustment, move a stop to another route/position (REQ-24)."""
    warnings = RoutePlanningService(db, request.app.state.settings).move_stop(stop_id, body.route_id, body.position)
    return {"warnings": {str(k): v for k, v in warnings.items()}}


@router.post("/plans/{plan_date}/approve")
def approve(plan_date: date, request: Request, user: User = Depends(requires("plan.edit", api=True)), db: Session = Depends(get_db)):
    """POST /plans/{date}/approve: approve the draft plan if it has no violations (REQ-27)."""
    request.app.state.jobs.assert_idle(plan_date)
    routes = RoutePlanningService(db, request.app.state.settings).approve(plan_date, user)
    return {"approved": [r.id for r in routes]}


@router.post("/plans/{plan_date}/dispatch")
def dispatch(plan_date: date, request: Request, user: User = Depends(requires("plan.edit", api=True)), db: Session = Depends(get_db)):
    """POST /plans/{date}/dispatch: release the approved plan to drivers (REQ-28)."""
    routes = DispatchService(db, request.app.state.settings).release(plan_date, user)
    return {"dispatched": [r.id for r in routes]}


@router.post("/plans/{plan_date}/recall")
def recall(plan_date: date, request: Request, user: User = Depends(requires("plan.edit", api=True)), db: Session = Depends(get_db)):
    """POST /plans/{date}/recall: undo dispatch while no stop is completed (REQ-36)."""
    routes = DispatchService(db, request.app.state.settings).recall(plan_date, user)
    return {"recalled": [r.id for r in routes]}


# ---------------------------------------------------------------- execution (4.5)
@router.get("/routes/{route_id}")
def get_route(route_id: int, request: Request, user: User = Depends(api_user), db: Session = Depends(get_db)):
    """GET /routes/{id}: one route; drivers only see their own (REQ-29, REQ-53)."""
    route = RouteRepository(db).find_full(route_id)
    ds = DispatchService(db, request.app.state.settings)
    if route is None or not ds.visible_to(route, user):
        raise NotFound("Route not found.")
    if user.role.value != "DRIVER":
        permit(user, "plan.view")
    return route_json(route, _now_s(request))


def _stop_action(action: str, stop_id: int, body: StatusIn, request: Request, user: User, db: Session) -> dict:
    """Shared body of the three driver status endpoints (arrived / delivered / failed)."""
    svc = DispatchService(db, request.app.state.settings)
    done = svc.already_applied(stop_id, user, action, body.reason)
    if done is not None:  # replay of an update that is already stored (REQ-34)
        return {"stop": stop_json(done, _now_s(request)), "route": route_json(done.route, _now_s(request)), "already_applied": True}
    kw = dict(lat=body.latitude, lng=body.longitude, recorded_at=body.recorded_at)
    if action == "arrived":
        stop = svc.mark_arrived(stop_id, user, **kw)
    elif action == "delivered":
        stop = svc.mark_delivered(stop_id, user, **kw)
    else:
        stop = svc.mark_failed(stop_id, user, body.reason, **kw)
    return {"stop": stop_json(stop, _now_s(request)), "route": route_json(stop.route, _now_s(request))}


@router.post("/stops/{stop_id}/arrived")
def stop_arrived(stop_id: int, body: StatusIn, request: Request, user: User = Depends(requires("stops.execute", api=True)), db: Session = Depends(get_db)):
    """POST /stops/{id}/arrived: driver reached the stop (REQ-32)."""
    return _stop_action("arrived", stop_id, body, request, user, db)


@router.post("/stops/{stop_id}/delivered")
def stop_delivered(stop_id: int, body: StatusIn, request: Request, user: User = Depends(requires("stops.execute", api=True)), db: Session = Depends(get_db)):
    """POST /stops/{id}/delivered: driver delivered the parcel (REQ-32)."""
    return _stop_action("delivered", stop_id, body, request, user, db)


@router.post("/stops/{stop_id}/failed")
def stop_failed(stop_id: int, body: StatusIn, request: Request, user: User = Depends(requires("stops.execute", api=True)), db: Session = Depends(get_db)):
    """POST /stops/{id}/failed: delivery failed, with a reason from the list (REQ-33)."""
    return _stop_action("failed", stop_id, body, request, user, db)


@router.post("/stops/{stop_id}/pod", status_code=201)
async def pod_upload(
    stop_id: int,
    request: Request,
    recipient_name: str = Form(""),
    signature_data: str = Form(""),
    latitude: float | None = Form(None),
    longitude: float | None = Form(None),
    captured_at: datetime | None = Form(None),
    photos: list[UploadFile] = File(default=[]),
    user: User = Depends(requires("stops.execute", api=True)),
    db: Session = Depends(get_db),
):
    """POST /stops/{id}/pod: store proof of delivery - name, signature, photos (REQ-37..41)."""
    settings = request.app.state.settings
    data = [await f.read(settings.max_photo_bytes + 1) for f in photos[:4] if f.filename]
    pod = PodService(db, settings).store(stop_id, user, recipient_name, signature_data, data, latitude, longitude, captured_at)
    return {"id": pod.id, "photos": len(pod.photos), "captured_at": pod.captured_at.isoformat()}


# ---------------------------------------------------------------- tracking (4.7)
@router.get("/board/{plan_date}")
def board(plan_date: date, request: Request, user: User = Depends(requires("plan.view", api=True)), db: Session = Depends(get_db)):
    """GET /board/{date}: dispatch board rows - counts, next stop, at-risk stops (REQ-43, REQ-44)."""
    now_s = _now_s(request)
    rows = DispatchService(db, request.app.state.settings).board(plan_date)
    return [
        {
            "route": route_json(p.route, now_s),
            "delivered": p.delivered,
            "failed": p.failed,
            "remaining": p.remaining,
            "at_risk": [s.order.reference for s in p.at_risk],
            "next_stop": p.next_stop.order.reference if p.next_stop else None,
        }
        for p in rows
    ]


@router.get("/reports/plan/{plan_date}")
def report_plan(plan_date: date, request: Request, user: User = Depends(requires("reports.view", api=True)), db: Session = Depends(get_db)):
    """GET /reports/plan/{date}: planned against actual for one plan (REQ-45)."""
    return ReportService(db, request.app.state.settings).plan_vs_actual(plan_date).__dict__


@router.get("/reports/range")
def report_range(start: date, end: date, request: Request, user: User = Depends(requires("reports.view", api=True)), db: Session = Depends(get_db)):
    """GET /reports/range: totals, success rate and failures over a date range (REQ-46)."""
    rep = ReportService(db, request.app.state.settings).range_report(start, end)
    return {
        "start": start.isoformat(), "end": end.isoformat(), "plans": rep.plans, "routes": rep.routes, "stops": rep.stops,
        "delivered": rep.delivered, "failed": rep.failed, "success_rate": rep.success_rate,
        "failures": [{"order": s.order.reference, "date": s.route.route_date.isoformat(), "reason": s.failure_reason} for s in rep.failures],
    }
