"""Small helpers shared by the HTML controllers.

Keywords and short forms used in this file
------------------------------------------
controller : web route handler: reads the request, calls a service, renders or redirects
HTTP 303   : 'See Other' redirect, used after a form post (post/redirect/get)
PRG        : post/redirect/get - after a form post, redirect so a refresh does not resubmit
service    : class holding business rules between controllers and repositories
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from datetime import date

from fastapi import Request
from fastapi.responses import RedirectResponse

from route_optimizer.core.timeutil import parse_date, today
from route_optimizer.services.errors import ServiceError
from route_optimizer.web.deps import flash


def back(url: str) -> RedirectResponse:
    """HTTP 303 See Other redirect (the 'redirect' in post/redirect/get)."""
    return RedirectResponse(url, status_code=303)


def day_param(request: Request, value: str | None) -> date:
    """Parse a YYYY-MM-DD query value, defaulting to today in the configured zone."""
    try:
        return parse_date(value, today(request.app.state.settings.timezone))
    except ValueError:
        raise ServiceError("Dates must look like YYYY-MM-DD.")


def attempt(request: Request, fn, ok: str | None = None, fail_url: str | None = None, ok_url: str | None = None):
    """Run a service call; flash the outcome and redirect (post/redirect/get)."""
    try:
        result = fn()
    except ServiceError as exc:
        request.state.db_rollback = True
        flash(request, exc.message, "error")
        return back(fail_url or ok_url or "/")
    if ok:
        flash(request, ok if isinstance(ok, str) else ok(result), "ok")
    return back(ok_url or fail_url or "/")


def opt_float(v: str | None) -> float | None:
    """Parse an optional decimal form field; blank means None."""
    v = (v or "").strip()
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        raise ServiceError(f"'{v}' is not a number.")


def opt_int(v: str | None) -> int | None:
    """Parse an optional whole-number form field; blank means None."""
    v = (v or "").strip()
    if not v:
        return None
    try:
        return int(v)
    except ValueError:
        raise ServiceError(f"'{v}' is not a whole number.")
