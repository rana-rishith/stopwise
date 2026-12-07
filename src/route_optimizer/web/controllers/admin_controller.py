"""Account administration (REQ-51) and the audit log viewer (SEC-6).

Keywords and short forms used in this file
------------------------------------------
RBAC       : role-based access control - permissions come from the user's role
audit log  : append-only record of security and plan events (SEC-6)
controller : web route handler: reads the request, calls a service, renders or redirects
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from route_optimizer.core import audit
from route_optimizer.models import RecordStatus, RoleType, User
from route_optimizer.repositories import UserRepository
from route_optimizer.services import AuthService
from route_optimizer.web.controllers._common import attempt
from route_optimizer.web.deps import get_db, render, requires

router = APIRouter(include_in_schema=False)


@router.get("/admin/users")
def users(request: Request, user: User = Depends(requires("users.manage")), db: Session = Depends(get_db)):
    """Account list with inline edit forms (administrators only, REQ-51)."""
    return render(request, "admin/users.html", users=UserRepository(db).find_all(), roles=list(RoleType), statuses=list(RecordStatus))


@router.post("/admin/users")
def create_user(
    request: Request,
    email: str = Form(""),
    full_name: str = Form(""),
    role: str = Form("DISPATCHER"),
    password: str = Form(""),
    contact_number: str = Form(""),
    license_no: str = Form(""),
    user: User = Depends(requires("users.manage")),
    db: Session = Depends(get_db),
):
    """Create an account with a role; driver accounts also get a Driver record."""
    svc = AuthService(db, request.app.state.settings)
    return attempt(
        request,
        lambda: svc.create_user(user, email, full_name, RoleType(role), password, contact_number, license_no),
        lambda u: f"Account created for {u.email}.",
        ok_url="/admin/users",
    )


@router.post("/admin/users/{user_id}")
def update_user(
    request: Request,
    user_id: int,
    full_name: str = Form(""),
    role: str = Form(...),
    status: str = Form(...),
    user: User = Depends(requires("users.manage")),
    db: Session = Depends(get_db),
):
    """Change an account's name, role or status."""
    svc = AuthService(db, request.app.state.settings)
    return attempt(
        request, lambda: svc.update_user(user, user_id, full_name, RoleType(role), RecordStatus(status)), "Account updated.", ok_url="/admin/users"
    )


@router.post("/admin/users/{user_id}/password")
def reset_password(
    request: Request, user_id: int, password: str = Form(""), user: User = Depends(requires("users.manage")), db: Session = Depends(get_db)
):
    """Administrator sets a new password and unlocks the account."""
    svc = AuthService(db, request.app.state.settings)
    return attempt(request, lambda: svc.reset_password(user, user_id, password), "Password reset; the account is unlocked.", ok_url="/admin/users")


@router.get("/admin/audit")
def audit_log(request: Request, user: User = Depends(requires("audit.view"))):
    """Show recent audit events (SEC-6)."""
    return render(request, "admin/audit.html", entries=audit.read_recent(300))
