"""PodController (Class Diagram 3) - SRS 4.6.

``upload`` is used by the driver screen; ``view`` by everyone allowed to
see the stop. Files are only reachable through short-lived signed links
bound to the viewer (SEC-7).

Keywords and short forms used in this file
------------------------------------------
POD          : proof of delivery - recipient name, signature, photos, GPS position
GPS          : Global Positioning System - here, the phone's latitude/longitude
bearer token : signed token sent as 'Authorization: Bearer <token>' by API clients
controller   : web route handler: reads the request, calls a service, renders or redirects
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from route_optimizer.models import RoleType, RouteStop, User
from route_optimizer.services import DispatchService, PodService, ServiceError
from route_optimizer.web.controllers._common import attempt, opt_float
from route_optimizer.web.deps import get_db, page_user, render, requires

router = APIRouter(include_in_schema=False)


def _visible_stop(request: Request, db: Session, stop_id: int, user: User) -> RouteStop:
    """Load a stop the user is allowed to see, or raise 'not found'."""
    stop = db.get(RouteStop, stop_id)
    if stop is None or not DispatchService(db, request.app.state.settings).visible_to(stop.route, user):
        raise ServiceError("Stop not found.")
    if user.role not in (RoleType.DRIVER,) and user.role.value not in ("ADMINISTRATOR", "DISPATCHER", "OPERATIONS_MANAGER"):
        raise ServiceError("Stop not found.")
    return stop


@router.get("/stops/{stop_id}")
def view(request: Request, stop_id: int, user: User = Depends(page_user), db: Session = Depends(get_db)):
    """Stop detail with its proof of delivery and signed photo links (SEC-7)."""
    stop = _visible_stop(request, db, stop_id, user)
    svc = PodService(db, request.app.state.settings)
    pod = stop.pod
    links = [f"/pod/files/{svc.file_token(pod, f, user)}" for f in pod.photos] if pod else []
    return render(request, "dispatch/stop.html", stop=stop, pod=pod, photo_links=links)


@router.post("/stops/{stop_id}/pod")
async def upload(
    request: Request,
    stop_id: int,
    recipient_name: str = Form(""),
    signature_data: str = Form(""),
    latitude: str = Form(""),
    longitude: str = Form(""),
    photos: list[UploadFile] = File(default=[]),
    user: User = Depends(requires("stops.execute")),
    db: Session = Depends(get_db),
):
    """No-JavaScript fallback for the driver's proof of delivery form."""
    data = []
    for f in photos[:4]:
        if f.filename:
            data.append(await f.read(request.app.state.settings.max_photo_bytes + 1))
    url = "/driver"
    return attempt(
        request,
        lambda: PodService(db, request.app.state.settings).store(
            stop_id, user, recipient_name, signature_data, data, opt_float(latitude), opt_float(longitude)
        ),
        "Proof of delivery saved.",
        ok_url=url,
        fail_url=f"/driver/stops/{stop_id}/pod",
    )


@router.post("/stops/{stop_id}/pod/delete")
def delete(
    request: Request, stop_id: int, reason: str = Form(""), user: User = Depends(requires("pod.delete")), db: Session = Depends(get_db)
):
    """Administrator deletes a POD record; the deletion is audited (REQ-42)."""
    return attempt(
        request,
        lambda: PodService(db, request.app.state.settings).delete(stop_id, user, reason),
        "Proof of delivery deleted and logged.",
        ok_url=f"/stops/{stop_id}",
    )


@router.get("/pod/files/{token}")
def file(request: Request, token: str, user: User = Depends(page_user), db: Session = Depends(get_db)):
    """Serve a POD photo for a valid, unexpired, user-bound token (SEC-7)."""
    path = PodService(db, request.app.state.settings).resolve_file(token, user)
    media = "image/png" if path.suffix == ".png" else "image/jpeg"
    return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=600"})
