"""ReportController - SRS 4.7 Reporting and Export (REQ-45 to REQ-48).

Keywords and short forms used in this file
------------------------------------------
CSV        : comma-separated values - spreadsheet import/export format
BOM        : byte order mark - invisible first character that tells Excel a CSV is UTF-8
UTF-8      : standard Unicode text encoding (REQ-1)
controller : web route handler: reads the request, calls a service, renders or redirects
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from route_optimizer.models import User
from route_optimizer.services import ReportService, ServiceError
from route_optimizer.web.controllers._common import day_param
from route_optimizer.web.deps import get_db, render, requires

router = APIRouter(include_in_schema=False)


@router.get("/reports")
def reports(
    request: Request,
    date: str | None = None,
    start: str | None = None,
    end: str | None = None,
    user: User = Depends(requires("reports.view")),
    db: Session = Depends(get_db),
):
    """Reports page: planned vs actual and the period summary."""
    d = day_param(request, date)
    e = day_param(request, end) if end else d
    s = day_param(request, start) if start else e - timedelta(days=6)
    if s > e:
        raise ServiceError("The start date must be on or before the end date.")
    svc = ReportService(db, request.app.state.settings)
    return render(request, "reports/index.html", day=d, start=s, end=e, pva=svc.plan_vs_actual(d), rng=svc.range_report(s, e))


@router.get("/reports/export.csv")
def export(request: Request, date: str | None = None, user: User = Depends(requires("reports.view")), db: Session = Depends(get_db)):
    """Download the plan as CSV, one row per stop (REQ-47)."""
    d = day_param(request, date)
    body = ReportService(db, request.app.state.settings).export_csv(d)
    return Response(
        "﻿" + body,  # BOM so spreadsheet apps detect UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=plan-{d.isoformat()}.csv"},
    )
