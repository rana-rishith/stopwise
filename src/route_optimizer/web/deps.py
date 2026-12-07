"""Request-scoped dependencies: database session, current user, permissions,
CSRF, flash messages and template rendering.

Keywords and short forms used in this file
------------------------------------------
session (web) : signed cookie that remembers who is signed in
bearer token  : signed token sent as 'Authorization: Bearer <token>' by API clients
CSRF          : cross-site request forgery; blocked with a per-session token on every form/API write
RBAC          : role-based access control - permissions come from the user's role
PRG           : post/redirect/get - after a form post, redirect so a refresh does not resubmit
Jinja         : the HTML template engine
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterator

from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from route_optimizer.core import audit
from route_optimizer.core.config import Settings
from route_optimizer.core.security import TokenSigner, fingerprint
from route_optimizer.models import RecordStatus, RoleType, User
from route_optimizer.services.auth_service import PERMISSIONS

TOKEN_SALT = "api-token"
CSRF_EXEMPT = {"/api/v1/auth/token"}  # credential exchange; issues a bearer token


class LoginRequired(Exception):
    """Raised on HTML pages; the app turns it into a redirect to /login."""


def get_settings_dep(request: Request) -> Settings:
    """Dependency: the app's Settings."""
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    """Dependency: one database session per request, rolled back on error and always closed."""
    db: Session = request.app.state.db.SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ---------------------------------------------------------------- sessions
def start_session(request: Request, user: User) -> None:
    """SEC-4: a fresh session per sign-in, bound to the password."""
    request.session.clear()
    now = int(time.time())
    request.session.update(
        uid=user.id, iat=now, seen=now, pwf=fingerprint(user.password_hash), sv=user.session_version or 0, csrf=secrets.token_urlsafe(32)
    )


def _session_user(request: Request, db: Session) -> User | None:
    """User from the signed session cookie, enforcing max age, idle timeout and password fingerprint (SEC-4)."""
    sess = request.session
    uid = sess.get("uid")
    if not uid:
        return None
    settings: Settings = request.app.state.settings
    now = int(time.time())
    if now - int(sess.get("iat", 0)) > settings.session_max_age_h * 3600 or now - int(sess.get("seen", 0)) > settings.session_idle_min * 60:
        sess.clear()
        return None
    user = db.get(User, uid)
    if (
        user is None
        or user.status != RecordStatus.ACTIVE
        or sess.get("pwf") != fingerprint(user.password_hash)
        or sess.get("sv", 0) != (user.session_version or 0)  # signed out (SEC-4)
    ):
        sess.clear()
        return None
    if now - int(sess.get("seen", 0)) > 30:
        sess["seen"] = now
    return user


def _bearer_user(request: Request, db: Session) -> User | None:
    """User from an 'Authorization: Bearer <token>' header (API clients, SRS 3.4)."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    settings: Settings = request.app.state.settings
    data = TokenSigner(settings.secret_key).loads(auth[7:].strip(), TOKEN_SALT, settings.session_max_age_h * 3600)
    if not data:
        return None
    user = db.get(User, data.get("uid"))
    if (
        user is None
        or user.status != RecordStatus.ACTIVE
        or data.get("pwf") != fingerprint(user.password_hash)
        or data.get("sv", 0) != (user.session_version or 0)  # signed out (SEC-4)
    ):
        return None
    request.state.bearer = True
    return user


def issue_token(settings: Settings, user: User) -> str:
    """Create a signed bearer token bound to the user's current password and session version."""
    return TokenSigner(settings.secret_key).dumps({"uid": user.id, "pwf": fingerprint(user.password_hash), "sv": user.session_version or 0}, TOKEN_SALT)


def _remember(request: Request, user: User) -> None:
    """Keep the user on request.state, plus a detached copy for error pages."""
    from types import SimpleNamespace

    request.state.user = user
    # Detached snapshot for error pages rendered after the session closes.
    request.state.user_view = SimpleNamespace(id=user.id, full_name=user.full_name, role=user.role, email=user.email)


def page_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Dependency for HTML pages: signed-in user or redirect to /login."""
    user = _session_user(request, db)
    if user is None:
        raise LoginRequired()
    _remember(request, user)
    return user


def api_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Dependency for the API: signed-in user (token or cookie) or HTTP 401.
    A request that carries a bearer header is judged by that token only."""
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        user = _bearer_user(request, db)
    else:
        user = _session_user(request, db)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in", headers={"WWW-Authenticate": "Bearer"})
    _remember(request, user)
    return user


def permit(user: User, action: str) -> None:
    """SEC-5 / REQ-55: server-side check for every request, logged on refusal."""
    if user.role not in PERMISSIONS.get(action, ()):
        audit.record("authorization_rejected", user.email, action=action, role=user.role.value)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role does not allow this action.")


def can(user: User | None, action: str) -> bool:
    """True when the user's role has the named permission (used by templates to show/hide controls)."""
    return user is not None and user.role in PERMISSIONS.get(action, ())


def requires(action: str, api: bool = False):
    """Dependency factory: signed-in user who also has the named permission."""
    base = api_user if api else page_user

    def dep(user: User = Depends(base)) -> User:
        """The generated dependency: authenticate, then authorise."""
        permit(user, action)
        return user

    return dep


# ---------------------------------------------------------------- CSRF
def csrf_token(request: Request) -> str:
    """Return (creating if needed) the session's CSRF token."""
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


async def verify_csrf(request: Request) -> None:
    """Synchroniser token on every state-changing cookie-authenticated
    request. Bearer-token API calls carry no cookie and need no token."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        # Only a *valid* token skips the CSRF check; a junk header must not
        # switch it off for a cookie-authenticated request.
        settings = request.app.state.settings
        token = request.headers["authorization"][7:].strip()
        if TokenSigner(settings.secret_key).loads(token, TOKEN_SALT, settings.session_max_age_h * 3600):
            return
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
    if request.url.path in CSRF_EXEMPT:
        return
    expected = request.session.get("csrf")
    sent = request.headers.get("x-csrf-token")
    if not sent:
        ctype = request.headers.get("content-type", "")
        if ctype.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
            form = await request.form()
            sent = form.get("csrf")
    if not expected or not sent or not secrets.compare_digest(str(sent), str(expected)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your form expired. Reload the page and try again.")


# ---------------------------------------------------------------- flash + render
def flash(request: Request, message: str, kind: str = "info") -> None:
    """Queue a one-time message for the next page (post/redirect/get pattern)."""
    msgs = request.session.get("flash", [])
    msgs.append([kind, message])
    request.session["flash"] = msgs[-5:]


def render(request: Request, template: str, status_code: int = 200, **ctx) -> HTMLResponse:
    """Render a template with the standard context (user, CSRF token, flashes, permissions)."""
    templates = request.app.state.templates
    user = getattr(request.state, "user", None)
    ctx.update(
        request=request,
        user=user,
        csrf=csrf_token(request),
        flashes=request.session.pop("flash", []),
        settings=request.app.state.settings,
        can=lambda action: can(user, action),
        Role=RoleType,
    )
    return templates.TemplateResponse(request, template, ctx, status_code=status_code)
