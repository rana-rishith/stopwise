"""ReportService - SRS 4.7 Tracking, Reporting and Export.

REQ-45 planned against actual for one plan
REQ-46 summary over a date range, with every failed stop and its reason
REQ-47 CSV export, one row per stop

Keywords and short forms used in this file
------------------------------------------
CSV    : comma-separated values - spreadsheet import/export format
matrix : DistanceMatrix: pairwise distances (m) and travel times (s) between all nodes
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from route_optimizer.core.config import Settings
from route_optimizer.core.timeutil import hhmm, local
from route_optimizer.models import Route, RouteStop, StopStatus
from route_optimizer.repositories import RouteRepository
from route_optimizer.services.route_planning_service import RoutePlanningService


@dataclass
class PlanVsActual:
    day: date
    routes: int
    planned_distance_km: float
    actual_distance_km: float
    planned_duration_min: int
    actual_duration_min: int
    stops_planned: int
    stops_delivered: int
    stops_failed: int


@dataclass
class RangeReport:
    start: date
    end: date
    plans: int
    routes: int
    stops: int
    delivered: int
    failed: int
    failures: list[RouteStop] = field(default_factory=list)

    @property
    def success_rate(self) -> float:
        """Delivered / (delivered + failed), in %."""
        done = self.delivered + self.failed
        return round(100.0 * self.delivered / done, 1) if done else 0.0


class ReportService:
    def __init__(self, session: Session, settings: Settings):
        """Bind repositories to the session."""
        self.s = session
        self.settings = settings
        self.routes = RouteRepository(session)

    def _actual(self, route: Route) -> tuple[float, int]:
        """Executed distance (planned legs, in the order stops were actually
        completed) and duration (dispatch to last completion)."""
        done = sorted((s for s in route.stops if s.completed_at), key=lambda s: s.completed_at)
        if not done:
            return 0.0, 0
        planner = RoutePlanningService(self.s, self.settings)
        cs, stops = planner._constraints_for(route)
        node = {s.id: k + 1 for k, s in enumerate(stops)}
        seq = [node[s.id] for s in done]
        dist = cs.m.route_distance(seq) if route.status.value == "COMPLETED" else (
            cs.m.route_distance(seq) - cs.m.distance[seq[-1]][0]
        )
        # Start: the planned departure on the route's own date (dispatch usually
        # happens the evening before, so dispatched_at would overstate it).
        from datetime import datetime as _dt
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(self.settings.timezone)
        start = _dt.combine(route.route_date, route.depart_time, tzinfo=tz) if route.depart_time else None
        first = done[0].act_arrival_time
        if first is not None:
            first = first if first.tzinfo else first.replace(tzinfo=ZoneInfo("UTC"))
            start = min(start, first) if start else first
        end = route.completed_at or done[-1].completed_at
        if end is not None and end.tzinfo is None:
            end = end.replace(tzinfo=ZoneInfo("UTC"))
        minutes = int((end - start).total_seconds() // 60) if start and end else 0
        return round(dist / 1000, 2), max(0, minutes)

    def plan_vs_actual(self, d: date) -> PlanVsActual:
        """Totals for one plan: planned vs executed distance, duration and stops."""
        routes = [r for r in self.routes.find_by_date(d) if r.status.value not in ("DRAFT", "APPROVED")]
        pd = ad = 0.0
        pm = am = 0
        planned = delivered = failed = 0
        for r in routes:
            pd += r.total_distance
            pm += r.total_duration
            dist, mins = self._actual(r)
            ad += dist
            am += mins
            planned += len(r.stops)
            c = r.counts()
            delivered += c["delivered"]
            failed += c["failed"]
        return PlanVsActual(d, len(routes), round(pd, 2), round(ad, 2), pm, am, planned, delivered, failed)

    def range_report(self, start: date, end: date) -> RangeReport:
        """Plans, routes, stops, success rate and failures over a period."""
        routes = self.routes.find_in_range(start, end)
        rep = RangeReport(start, end, plans=len({r.route_date for r in routes}), routes=len(routes), stops=0, delivered=0, failed=0)
        for r in routes:
            for s in r.stops:
                rep.stops += 1
                if s.status == StopStatus.DELIVERED:
                    rep.delivered += 1
                elif s.status == StopStatus.FAILED:
                    rep.failed += 1
                    rep.failures.append(s)
        return rep

    def export_csv(self, d: date) -> str:
        """CSV text, one row per stop, with planned and actual times."""
        buf = io.StringIO()
        w = csv.writer(buf)
        safe = _cell  # neutralise spreadsheet formulas in free-text cells
        w.writerow(
            [
                "route", "vehicle", "driver", "sequence", "order_reference", "recipient", "address",
                "window_start", "window_end", "planned_arrival", "actual_arrival", "outcome",
                "failure_reason", "pod_recipient",
            ]
        )
        tz = self.settings.timezone
        for r in self.routes.find_by_date(d):
            for s in r.stops:
                act = local(s.act_arrival_time, tz)
                w.writerow(
                    [
                        r.code, r.vehicle.reg_number, r.driver.name if r.driver else "", s.sequence_no,
                        safe(s.order.reference), safe(s.order.customer.name), safe(s.order.customer.address),
                        hhmm(s.order.window_start), hhmm(s.order.window_end), hhmm(s.est_arrival_time),
                        act.strftime("%H:%M") if act else "", s.status.value, safe(s.failure_reason),
                        safe(s.pod.recipient_name) if s.pod else "",
                    ]
                )
        return buf.getvalue()


def _cell(value) -> str:
    """CSV/formula injection guard: a cell starting with = + - @ (or a tab/CR)
    would run as a formula in Excel, so it is prefixed with an apostrophe."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
