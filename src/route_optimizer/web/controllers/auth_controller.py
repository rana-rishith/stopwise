"""AuthController (Class Diagram 3): sign in, sign out, own password, dashboard.

Keywords and short forms used in this file
------------------------------------------
session (web) : signed cookie that remembers who is signed in
lockout       : temporary account lock after repeated failed sign-ins (SEC-3)
CSRF          : cross-site request forgery; blocked with a per-session token on every form/API write
PRG           : post/redirect/get - after a form post, redirect so a refresh does not resubmit
controller    : web route handler: reads the request, calls a service, renders or redirects
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from route_optimizer.core import audit
from route_optimizer.models import RoleType, User
from route_optimizer.repositories import CustomerRepository, OrderRepository, RouteRepository
from route_optimizer.services import AuthService, DispatchService, RoutePlanningService, ServiceError, plan_status
from route_optimizer.web.controllers._common import back, day_param
from route_optimizer.web.deps import flash, get_db, page_user, render, start_session

router = APIRouter(include_in_schema=False)


@router.get("/login")
def login_form(request: Request, next: str = "/"):
    """Show the sign-in page (or go home if already signed in)."""
    if request.session.get("uid"):
        return back("/")
    return render(request, "auth/login.html", next=next if next.startswith("/") else "/")


@router.post("/login")
def login(request: Request, email: str = Form(""), password: str = Form(""), next: str = Form("/"), db: Session = Depends(get_db)):
    """Check credentials (with lockout, SEC-3), start a fresh session, send drivers to /driver."""
    try:
        user = AuthService(db, request.app.state.settings).authenticate(email, password)
    except ServiceError as exc:
        return render(request, "auth/login.html", status_code=401, error=exc.message, email=email, next=next)
    start_session(request, user)
    if user.role == RoleType.DRIVER:
        return back("/driver")
    return back(next if next.startswith("/") and not next.startswith("//") and "\\" not in next else "/")


@router.post("/logout")
def logout(request: Request, user: User = Depends(page_user), db: Session = Depends(get_db)):
    """End the session and log the sign-out. Bumping session_version makes the
    old cookie useless on the server too, even if someone copied it (SEC-4)."""
    user.session_version = (user.session_version or 0) + 1
    db.commit()
    audit.record("sign_out", user.email)
    request.session.clear()
    return back("/login?signed_out=1")


@router.get("/account/password")
def password_form(request: Request, user: User = Depends(page_user)):
    """Show the change-password form."""
    return render(request, "auth/password.html")


@router.post("/account/password")
def change_password(
    request: Request,
    current: str = Form(""),
    new: str = Form(""),
    confirm: str = Form(""),
    user: User = Depends(page_user),
    db: Session = Depends(get_db),
):
    """Change own password; other sessions end because the password fingerprint changes (SEC-4)."""
    if new != confirm:
        flash(request, "The new passwords do not match.", "error")
        return back("/account/password")
    try:
        AuthService(db, request.app.state.settings).change_password(user, current, new)
    except ServiceError as exc:
        flash(request, exc.message, "error")
        return back("/account/password")
    start_session(request, user)  # SEC-4: other sessions end, this one continues
    flash(request, "Password changed.", "ok")
    return back("/")


@router.get("/")
def dashboard(request: Request, date: str | None = None, user: User = Depends(page_user), db: Session = Depends(get_db)):
    """Home page for staff: the day's workflow steps, key figures, routes and progress."""
    if user.role == RoleType.DRIVER:
        return back("/driver")
    settings = request.app.state.settings
    d = day_param(request, date)
    routes = RouteRepository(db).find_by_date(d)
    orders = OrderRepository(db).find_by_date(d)
    planner = RoutePlanningService(db, settings)
    board = DispatchService(db, settings).board(d)
    return render(
        request,
        "dashboard/index.html",
        day=d,
        routes=routes,
        status=plan_status(routes),
        orders=orders,
        pending=[o for o in orders if o.status.value == "PENDING"],
        unresolved=len(CustomerRepository(db).find_unresolved()),
        board=board,
        capacity=planner.capacity_check(d),
        recent_days=RouteRepository(db).plan_dates(8),
    )
