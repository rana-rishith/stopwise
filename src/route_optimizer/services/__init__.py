"""Service layer (Class Diagram 3): business rules between controllers and repositories."""

from route_optimizer.integrations.geocoding import GeocodeResult, NominatimGeocoder, NullGeocoder, make_geocoder
from route_optimizer.services.auth_service import PERMISSIONS, AuthService
from route_optimizer.services.dispatch_service import DispatchService, RouteProgress
from route_optimizer.services.errors import Conflict, Forbidden, NotFound, ServiceError
from route_optimizer.services.fleet_service import FleetService
from route_optimizer.services.order_service import CSV_TEMPLATE_HEADER, ImportReport, OrderInput, OrderService
from route_optimizer.services.pod_service import PodService
from route_optimizer.services.report_service import ReportService
from route_optimizer.services.route_planning_service import CapacityCheck, PlanSummary, RoutePlanningService, plan_status
from route_optimizer.services.solver_jobs import SolverJob, SolverJobManager

__all__ = [
    "CSV_TEMPLATE_HEADER",
    "PERMISSIONS",
    "AuthService",
    "CapacityCheck",
    "Conflict",
    "DispatchService",
    "FleetService",
    "Forbidden",
    "GeocodeResult",
    "ImportReport",
    "NominatimGeocoder",
    "NotFound",
    "NullGeocoder",
    "OrderInput",
    "OrderService",
    "PlanSummary",
    "PodService",
    "ReportService",
    "RouteProgress",
    "RoutePlanningService",
    "ServiceError",
    "SolverJob",
    "SolverJobManager",
    "make_geocoder",
    "plan_status",
]
