"""Driver screens - SRS 4.5/4.6 from the driver's side, Figure 5.3.

The pages are thin: status changes and proof of delivery go through the
REST API from JavaScript, which queues them on the phone while offline
and replays them in order when the signal returns (REQ-34, REQ-41).

Keywords and short forms used in this file
------------------------------------------
POD            : proof of delivery - recipient name, signature, photos, GPS position
IndexedDB      : browser database used as the driver's offline outbox (REQ-34, REQ-41)
service worker : browser script that caches the driver page so it opens offline
Maps URLs      : Google's free deep links that open Google Maps directions without an API key
controller     : web route handler: reads the request, calls a service, renders or redirects
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from route_optimizer.core.timeutil import today
from route_optimizer.models import RouteStop, User
from route_optimizer.repositories import DepotRepository, DriverRepository, RouteRepository
from route_optimizer.services import ServiceError
from route_optimizer.web.controllers._common import back
from route_optimizer.web.deps import get_db, render, requires

router = APIRouter(include_in_schema=False)


@router.get("/driver")
def driver_home(request: Request, user: User = Depends(requires("stops.execute")), db: Session = Depends(get_db)):
    """Driver's phone screen: safety notice once per shift (SAF-4), then the next stop."""
    settings = request.app.state.settings
    d = today(settings.timezone)
    # SAF-4: safety notice acknowledged once per shift (per day, per sign-in)
    if request.session.get("safety_ack") != d.isoformat():
        return render(request, "driver/safety.html")
    driver = DriverRepository(db).find_by_user(user.id)
    routes = RouteRepository(db).find_for_driver(driver.id) if driver else []
    active = [r for r in routes if r.status.value in ("DISPATCHED", "IN_PROGRESS")]
    route = active[0] if active else None
    depot = DepotRepository(db).find_default()
    nxt = next((s for s in route.stops if s.is_open), None) if route else None
    payload = {
        "userId": user.id,  # outbox items are tagged with it (shared phones)
        "routeId": route.id if route else None,
        "stops": [
            {"id": s.id, "seq": s.sequence_no, "status": s.status.value, "ref": s.order.reference}
            for s in (route.stops if route else [])
        ],
        "reasons": list(settings.failure_reasons),
    }
    return render(
        request,
        "driver/home.html",
        route=route,
        next_stop=nxt,
        depot=depot,
        later=[s for s in route.stops if s.is_open and s is not nxt] if route else [],
        done=[s for s in route.stops if not s.is_open] if route else [],
        history=[r for r in routes if r.status.value == "COMPLETED"][:5],
        payload=json.dumps(payload),
        reasons=settings.failure_reasons,
    )


@router.post("/driver/safety")
def ack_safety(request: Request, user: User = Depends(requires("stops.execute"))):
    """Record that the driver acknowledged today's safety notice."""
    request.session["safety_ack"] = today(request.app.state.settings.timezone).isoformat()
    return back("/driver")


@router.get("/driver/stops/{stop_id}/pod")
def pod_form(request: Request, stop_id: int, user: User = Depends(requires("stops.execute")), db: Session = Depends(get_db)):
    """No-JavaScript fallback page for capturing proof of delivery."""
    stop = db.get(RouteStop, stop_id)
    driver = DriverRepository(db).find_by_user(user.id)
    if stop is None or (driver is not None and stop.route.driver_id != driver.id) or (driver is None and user.role.value != "ADMINISTRATOR"):
        raise ServiceError("Stop not found.")
    return render(request, "driver/pod.html", stop=stop)


@router.get("/sw.js")
def service_worker():
    """Served from the site root so it may control /driver."""
    from pathlib import Path

    from fastapi.responses import FileResponse

    path = Path(__file__).resolve().parent.parent / "static" / "js" / "sw.js"
    return FileResponse(path, media_type="text/javascript", headers={"Cache-Control": "no-cache"})
