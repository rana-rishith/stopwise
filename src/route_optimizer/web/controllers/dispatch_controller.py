"""DispatchController (Class Diagram 3) - SRS 4.5 and 4.7 (dispatch board).

Keywords and short forms used in this file
------------------------------------------
controller : web route handler: reads the request, calls a service, renders or redirects
ETA        : estimated time of arrival
PRG        : post/redirect/get - after a form post, redirect so a refresh does not resubmit
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from route_optimizer.core.timeutil import now_utc, seconds_of_day
from route_optimizer.models import User
from route_optimizer.services import DispatchService
from route_optimizer.web.controllers._common import attempt, day_param
from route_optimizer.web.deps import get_db, render, requires

router = APIRouter(include_in_schema=False)


@router.post("/plan/dispatch")
def dispatch(request: Request, date: str = Form(...), user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)):
    """Release the approved plan to the drivers (REQ-28)."""
    d = day_param(request, date)
    svc = DispatchService(db, request.app.state.settings)
    return attempt(request, lambda: svc.release(d, user), "Plan dispatched. Drivers can now see their routes.", ok_url=f"/board?date={d}",
                   fail_url=f"/plan/review?date={d}")


@router.post("/plan/recall")
def recall(request: Request, date: str = Form(...), user: User = Depends(requires("plan.edit")), db: Session = Depends(get_db)):
    """Recall a dispatched plan to draft (REQ-36)."""
    d = day_param(request, date)
    svc = DispatchService(db, request.app.state.settings)
    return attempt(request, lambda: svc.recall(d, user), "Plan recalled to draft.", ok_url=f"/plan/review?date={d}", fail_url=f"/board?date={d}")


@router.get("/board")
def board(request: Request, date: str | None = None, user: User = Depends(requires("plan.view")), db: Session = Depends(get_db)):
    """Dispatch board page, auto-refreshing every 10 s (REQ-43, PER-5)."""
    settings = request.app.state.settings
    d = day_param(request, date)
    rows = DispatchService(db, settings).board(d)
    return render(request, "dispatch/board.html", day=d, rows=rows, now_s=seconds_of_day(now_utc(), settings.timezone))
