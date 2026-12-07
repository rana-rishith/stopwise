"""Application factory.

Keywords and short forms used in this file
------------------------------------------
ASGI          : Asynchronous Server Gateway Interface - how uvicorn runs FastAPI
Jinja         : the HTML template engine
session (web) : signed cookie that remembers who is signed in
CSRF          : cross-site request forgery; blocked with a per-session token on every form/API write
API           : application programming interface; here the versioned REST interface under /api/v1
JSON          : JavaScript Object Notation - the API's data format
HTTP 303      : 'See Other' redirect, used after a form post (post/redirect/get)
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from route_optimizer import __version__
from route_optimizer.core import audit
from route_optimizer.core.config import Settings, get_settings
from route_optimizer.core.db import Database
from route_optimizer.core.timeutil import fmt_km, fmt_minutes, hhmm, local
from route_optimizer.integrations import google_maps as maps
from route_optimizer.models import time_to_s
from route_optimizer.services.errors import ServiceError
from route_optimizer.services.solver_jobs import SolverJobManager
from route_optimizer.web.deps import LoginRequired, verify_csrf
from route_optimizer.web.middleware import BodyLimitMiddleware, SecurityHeadersMiddleware

HERE = Path(__file__).resolve().parent
APP_VERSION = __version__  # from route_optimizer/__init__.py; keep in step with pyproject.toml
log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, create_tables: bool = True) -> FastAPI:
    """Application factory: build the FastAPI app, wire settings, database, templates, routers and error pages."""
    settings = settings or get_settings()
    audit.setup_logging()
    audit.configure(settings.audit_log)
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    settings.cache_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(
        title="Route Optimizer API",
        version=APP_VERSION,
        description="Delivery Route Planning and Dispatch System - REST interface (SRS 3.3).",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
        dependencies=[Depends(verify_csrf)],
    )
    app.state.settings = settings
    app.state.db = Database(settings.database_url)
    if create_tables:
        app.state.db.create_all()
    app.state.jobs = SolverJobManager(app.state.db, settings)

    templates = Jinja2Templates(directory=str(HERE / "templates"))
    env = templates.env
    # asset_v: appended to /static/ links (?v=) so browsers fetch new CSS/JS after an upgrade.
    env.globals.update(maps=maps, time_to_s=time_to_s, asset_v=APP_VERSION)
    env.filters.update(
        hhmm=hhmm,
        km=fmt_km,
        minutes=fmt_minutes,
        local=lambda dt, fmt="%d %b %H:%M": (local(dt, settings.timezone).strftime(fmt) if dt else ""),
        title_case=lambda s: str(s).replace("_", " ").title(),
    )
    app.state.templates = templates

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="ro_session",
        max_age=settings.session_max_age_h * 3600,
        same_site="lax",
        https_only=settings.secure_cookies,
    )
    # Outermost first: size limit before anything reads the body (SEC-8),
    # security headers on every response.
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(BodyLimitMiddleware)
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    from route_optimizer.api.v1 import router as api_router
    from route_optimizer.web.controllers import (
        admin_controller,
        auth_controller,
        dispatch_controller,
        driver_controller,
        fleet_controller,
        order_controller,
        planning_controller,
        pod_controller,
        report_controller,
    )

    for mod in (
        auth_controller,
        order_controller,
        planning_controller,
        dispatch_controller,
        pod_controller,
        fleet_controller,
        report_controller,
        admin_controller,
        driver_controller,
    ):
        app.include_router(mod.router)
    app.include_router(api_router)

    @app.get("/health", include_in_schema=False)
    def health():
        """OTH-11: database plus external service configuration."""
        from sqlalchemy import text

        out = {"status": "ok", "database": "ok", "routing": settings.routing_provider, "geocoder": settings.geocoder}
        if "ors" in (settings.routing_provider, settings.geocoder):
            # Report only whether the key is present, never the key itself.
            out["ors_api_key"] = "set" if settings.ors_api_key else "missing"
        try:
            with app.state.db.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception:  # pragma: no cover
            logging.getLogger(__name__).exception("health check: database error")
            out.update(status="degraded", database="error")  # no details to unauthenticated callers
        return JSONResponse(out, status_code=200 if out["status"] == "ok" else 503)

    # ------------------------------------------------------------ errors
    def wants_json(request: Request) -> bool:
        """True when the caller is an API client (path under /api/ or Accept: application/json)."""
        return request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", "")

    @app.exception_handler(LoginRequired)
    async def _login(request: Request, exc: LoginRequired):
        """Redirect an anonymous browser to the sign-in page, remembering where it was going."""
        nxt = request.url.path if request.method == "GET" else "/"
        return RedirectResponse(f"/login?next={nxt}", status_code=303)

    @app.exception_handler(ServiceError)
    async def _service_error(request: Request, exc: ServiceError):
        """Turn a business-rule ServiceError into JSON for the API or an error page for browsers."""
        if wants_json(request):
            return JSONResponse({"detail": exc.message}, status_code=exc.status_code)
        return _error_page(request, exc.status_code, exc.message)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException):
        """Same as above for FastAPI's HTTPException (401/403/404...)."""
        if wants_json(request):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))
        return _error_page(request, exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        """Report invalid form/JSON fields (HTTP 422 Unprocessable Entity) without echoing raw input."""
        if wants_json(request):
            errors = [{"loc": list(e.get("loc", [])), "msg": e.get("msg", ""), "type": e.get("type", "")} for e in exc.errors()]
            return JSONResponse({"detail": errors}, status_code=422)
        msgs = "; ".join(f"{'.'.join(str(x) for x in e['loc'][1:])}: {e['msg']}" for e in exc.errors())
        return _error_page(request, 422, f"Some fields are invalid: {msgs}")

    def _error_page(request: Request, code: int, message: str) -> HTMLResponse:
        """Render error.html using a detached snapshot of the user (the DB session may be closed)."""
        from route_optimizer.models import RoleType
        from route_optimizer.web.deps import can

        view = getattr(request.state, "user_view", None)
        return templates.TemplateResponse(
            request,
            "layout/error.html",
            {"request": request, "code": code, "message": message, "user": view, "Role": RoleType,
             "flashes": [], "csrf": request.session.get("csrf", ""), "settings": settings, "can": lambda a: can(view, a)},
            status_code=code,
        )

    return app
