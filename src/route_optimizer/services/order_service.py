"""OrderService (Class Diagram 3) - stop and order import, SRS 4.1.

REQ-1  CSV with the required columns, UTF-8
REQ-2  per-row validation
REQ-3  rejected rows reported with line number and reason; valid rows kept
REQ-4  geocoding with stored confidence; low confidence -> unresolved
REQ-5  unresolved stops excluded from planning; fix address or place on map
REQ-6  create, view, edit, delete a stop; locked once its plan is dispatched

Keywords and short forms used in this file
------------------------------------------
CSV       : comma-separated values - spreadsheet import/export format
UTF-8     : standard Unicode text encoding (REQ-1)
BOM       : byte order mark - invisible first character that tells Excel a CSV is UTF-8
geocoding : turning an address into latitude/longitude
TW        : time window - earliest and latest time service may start at a stop
DTO       : data transfer object - plain data passed between layers (e.g. OrderInput)
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import csv
import io
import logging
import math
from dataclasses import dataclass, field
from datetime import date, time

from sqlalchemy.orm import Session

from route_optimizer.core.config import Settings
from route_optimizer.core.timeutil import parse_hhmm
from route_optimizer.integrations.geocoding import Geocoder
from route_optimizer.models import Customer, GeocodeStatus, Order, OrderStatus, RouteStatus
from route_optimizer.repositories import CustomerRepository, OrderRepository
from route_optimizer.services.errors import Conflict, NotFound, ServiceError

log = logging.getLogger(__name__)

# REQ-1 column names. Aliases are accepted so a spreadsheet export works.
REQUIRED = {
    "reference": ("reference", "stop_reference", "stop reference", "ref"),
    "recipient_name": ("recipient_name", "recipient name", "recipient", "customer_name", "name"),
    "address": ("address",),
    "demand": ("demand", "demand_kg"),
    "service_duration": ("service_duration", "service duration", "service_min"),
    "earliest": ("earliest", "earliest_delivery_time", "window_start", "earliest delivery time"),
    "latest": ("latest", "latest_delivery_time", "window_end", "latest delivery time"),
}
OPTIONAL = {
    "latitude": ("latitude", "lat"),
    "longitude": ("longitude", "lng", "lon"),
    "delivery_date": ("delivery_date", "date", "order_date"),
    "priority": ("priority",),
    "notes": ("notes", "note"),
    "phone": ("phone", "contact_number"),
}
CSV_TEMPLATE_HEADER = list(REQUIRED) + ["latitude", "longitude", "delivery_date", "priority", "notes"]


@dataclass
class OrderInput:
    recipient_name: str
    address: str
    demand: float
    service_duration: int
    window_start: str | time
    window_end: str | time
    order_date: date
    reference: str = ""
    latitude: float | None = None
    longitude: float | None = None
    priority: int = 0
    notes: str = ""
    phone: str = ""
    customer_id: int | None = None


@dataclass
class ImportReport:
    accepted: int = 0
    rejected: list[tuple[int, str]] = field(default_factory=list)  # (line, reason)
    needs_geocoding: int = 0


class OrderService:
    def __init__(self, session: Session, settings: Settings):
        """Bind repositories to the session."""
        self.s = session
        self.settings = settings
        self.orders = OrderRepository(session)
        self.customers = CustomerRepository(session)

    # --- Class Diagram 3 operations --------------------------------------
    @staticmethod
    def validate_window(start: time, end: time) -> None:
        """Reject a window whose start is after its end (REQ-2)."""
        if start > end:
            raise ServiceError("Earliest delivery time is later than the latest delivery time.")

    def get_pending(self, d: date) -> list[Order]:
        """Orders for a date that are not on any route."""
        return self.orders.find_unassigned(d)

    def create_order(self, o: OrderInput, commit: bool = True) -> Order:
        """Validate and save one order (REQ-6)."""
        order = self._build(o)
        self.orders.save(order)
        if commit:
            self.s.commit()
        return order

    # --- validation shared by manual entry and import ---------------------
    def _build(self, o: OrderInput, existing: Order | None = None) -> Order:
        """Shared validation for create/update; customer is created last so errors leave no rows behind."""
        ref = (o.reference or "").strip()
        if existing is None:
            if not ref:
                ref = self.orders.next_reference()
            elif self.orders.find_by_reference(ref):
                raise Conflict(f"Stop reference {ref} already exists.")
        name = (o.recipient_name or "").strip()
        address = (o.address or "").strip()
        if o.customer_id is None and not name:
            raise ServiceError("Recipient name is required.")
        if o.customer_id is None and not address:
            raise ServiceError("Address is required.")
        if not isinstance(o.demand, (int, float)) or math.isnan(o.demand) or o.demand < 0:
            raise ServiceError("Demand must be a number that is zero or more.")
        if not isinstance(o.service_duration, int) or o.service_duration < 0:
            raise ServiceError("Service duration must be a whole number of minutes that is zero or more.")
        start = o.window_start if isinstance(o.window_start, time) else parse_hhmm(o.window_start)
        end = o.window_end if isinstance(o.window_end, time) else parse_hhmm(o.window_end)
        self.validate_window(start, end)
        if o.customer_id is not None:
            customer = self.customers.find_by_id(o.customer_id)
            if customer is None:
                raise NotFound("Customer not found.")
        else:
            customer = self._customer(name, address, o.latitude, o.longitude, o.phone)
        order = existing or Order(reference=ref[:40])
        order.customer = customer
        order.order_date = o.order_date
        order.demand = float(o.demand)
        order.service_duration = int(o.service_duration)
        order.window_start, order.window_end = start, end
        order.priority = int(o.priority or 0)
        order.notes = (o.notes or "")[:2000]
        if existing is None:
            order.status = OrderStatus.PENDING
        return order

    def _customer(self, name: str, address: str, lat: float | None, lng: float | None, phone: str = "") -> Customer:
        """Reuse or create the customer; given coordinates mark it resolved."""
        if (lat is None) != (lng is None):
            raise ServiceError("Give both latitude and longitude, or neither.")
        if lat is not None and not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ServiceError("Coordinates are out of range.")
        c = self.customers.find_match(name, address)
        if c is not None and lat is not None and c.get_location() is not None:
            # Same name and address but different coordinates: create a new
            # customer instead of moving the existing one, whose other orders
            # may already be on an approved or dispatched route.
            if abs(c.latitude - lat) > 1e-6 or abs(c.longitude - lng) > 1e-6:
                c = None
        if c is None:
            c = Customer(name=name[:120], address=address[:255], phone=(phone or "")[:32])
            self.customers.save(c)
            c.geocode_status = GeocodeStatus.PENDING
        if lat is not None and c.get_location() is None:
            c.latitude, c.longitude = lat, lng
            c.geocode_status, c.geocode_confidence = GeocodeStatus.RESOLVED, 1.0
        return c

    # --- REQ-1..3: CSV import -----------------------------------------------
    def import_csv(self, raw: bytes, default_date: date) -> ImportReport:
        """Parse, validate row by row, import good rows, report bad ones (REQ-1..3)."""
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ServiceError("The file is not UTF-8 encoded text. Save it as 'CSV UTF-8' and try again.")
        # Excel in many locales saves CSV with semicolons; detect the delimiter.
        try:
            dialect = csv.Sniffer().sniff(text.split("\n", 1)[0], delimiters=",;\t")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        header = [h.strip().lower() for h in (reader.fieldnames or [])]
        cols = {}
        missing = []
        for key, aliases in REQUIRED.items():
            hit = next((h for h in header if h in aliases), None)
            if hit is None:
                missing.append(key)
            cols[key] = hit
        if missing:
            raise ServiceError("The file is missing required columns: " + ", ".join(missing))
        for key, aliases in OPTIONAL.items():
            cols[key] = next((h for h in header if h in aliases), None)
        reader.fieldnames = header

        rows, line_numbers = [], []
        for row in reader:
            rows.append(row)
            line_numbers.append(reader.line_num)  # physical line where the row ends (quoted newlines, blank lines)
        if len(rows) > self.settings.max_import_rows:
            raise ServiceError(f"The file has {len(rows)} rows; the limit is {self.settings.max_import_rows} per upload.")

        report = ImportReport()
        seen: set[str] = set()
        for line, row in zip(line_numbers, rows, strict=True):
            def get(k: str, row: dict = row) -> str:
                return (row.get(cols[k]) or "").strip() if cols[k] else ""

            ref = get("reference")
            try:
                if not ref:
                    raise ServiceError("stop reference is blank")
                if len(ref) > 40:
                    raise ServiceError("stop reference is longer than 40 characters")
                if ref in seen:
                    raise ServiceError(f"stop reference {ref} appears more than once in the file")
                seen.add(ref)
                lat, lng = get("latitude"), get("longitude")
                data = OrderInput(
                    reference=ref,
                    recipient_name=get("recipient_name"),
                    address=get("address"),
                    demand=_num(get("demand"), "demand"),
                    service_duration=_int(get("service_duration") or "0", "service duration"),
                    window_start=get("earliest"),
                    window_end=get("latest"),
                    order_date=_date(get("delivery_date")) if get("delivery_date") else default_date,
                    latitude=_num(lat, "latitude") if lat else None,
                    longitude=_num(lng, "longitude") if lng else None,
                    priority=_int(get("priority") or "0", "priority"),
                    notes=get("notes"),
                    phone=get("phone"),
                )
                with self.s.begin_nested():
                    order = self.create_order(data, commit=False)
                report.accepted += 1
                if order.customer.geocode_status == GeocodeStatus.PENDING:
                    report.needs_geocoding += 1
            except (ServiceError, ValueError) as exc:
                msg = exc.message if isinstance(exc, ServiceError) else str(exc)
                report.rejected.append((line, msg[0].upper() + msg[1:] if msg else "invalid row"))
        self.s.commit()
        return report

    # --- REQ-4/5: geocoding -----------------------------------------------
    def geocode_pending(self, geocoder: Geocoder, limit: int = 200) -> int:
        """Resolve customers waiting for coordinates. Returns how many resolved."""
        resolved = 0
        for c in self.customers.find_pending_geocode(limit):
            hit = geocoder.geocode(c.address)
            if hit is not None and hit.confidence >= self.settings.geocode_min_confidence:
                c.latitude, c.longitude = hit.lat, hit.lng
                c.geocode_status, c.geocode_confidence = GeocodeStatus.RESOLVED, hit.confidence
                resolved += 1
            else:
                c.geocode_status = GeocodeStatus.UNRESOLVED
                c.geocode_confidence = hit.confidence if hit else 0.0
            self.s.commit()
        return resolved

    def _assert_not_in_use(self, c: Customer) -> None:
        """A customer on an approved or dispatched route must not move."""
        for o in c.orders:
            if o.route_stop is not None and o.route_stop.route.status != RouteStatus.DRAFT:
                raise Conflict("This customer is on an approved or dispatched route, so the location cannot change now.")

    def set_location(self, customer_id: int, lat: float, lng: float) -> Customer:
        """REQ-5: the dispatcher places the stop on the map."""
        c = self.customers.find_by_id(customer_id)
        if c is None:
            raise NotFound("Customer not found.")
        self._assert_not_in_use(c)
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ServiceError("Coordinates are out of range.")
        c.latitude, c.longitude = lat, lng
        c.geocode_status, c.geocode_confidence = GeocodeStatus.RESOLVED, 1.0
        self.s.commit()
        return c

    def correct_address(self, customer_id: int, address: str) -> Customer:
        """Save a new address and queue it for geocoding again."""
        c = self.customers.find_by_id(customer_id)
        if c is None:
            raise NotFound("Customer not found.")
        if not address.strip():
            raise ServiceError("Address is required.")
        self._assert_not_in_use(c)
        c.address = address.strip()[:255]
        c.geocode_status = GeocodeStatus.PENDING
        self.s.commit()
        return c

    # --- REQ-6: edit / delete / cancel --------------------------------------
    def _editable(self, order_id: int) -> Order:
        """Order that may still change, or Conflict (REQ-6)."""
        order = self.orders.find_by_id(order_id)
        if order is None:
            raise NotFound("Order not found.")
        stop = order.route_stop
        if not order.is_editable or (stop is not None and stop.route.status != RouteStatus.DRAFT):
            raise Conflict("This stop belongs to an approved or dispatched plan and cannot be changed.")
        return order

    def _take_off_route(self, order: Order) -> None:
        """Remove the order's draft stop; delete the route if it becomes empty
        (ERD: a route contains at least one stop)."""
        stop = order.route_stop
        if stop is None:
            return
        route = stop.route
        route.stops.remove(stop)
        self.s.delete(stop)
        self.s.flush()
        if not route.stops:
            self.s.delete(route)
        else:
            route.resequence()
        order.status = OrderStatus.PENDING
        self.s.flush()

    def update_order(self, order_id: int, o: OrderInput) -> Order:
        """Apply edits to an editable order. Changing the date moves it off
        its draft route (it belongs to another day's plan now)."""
        order = self._editable(order_id)
        o.customer_id = o.customer_id or None
        old_date = order.order_date
        self._build(o, existing=order)
        if order.order_date != old_date:
            self._take_off_route(order)
            order.unassigned_reason = ""
        self.s.commit()
        return order

    def delete_order(self, order_id: int) -> None:
        """Delete an editable order (and its draft stop)."""
        order = self._editable(order_id)
        self._take_off_route(order)
        self.s.delete(order)
        self.s.commit()

    def cancel(self, order_id: int) -> Order:
        """Cancel a pending or failed order."""
        order = self.orders.find_by_id(order_id)
        if order is None:
            raise NotFound("Order not found.")
        if order.status not in (OrderStatus.PENDING, OrderStatus.FAILED):
            raise Conflict("Only pending or failed orders can be cancelled.")
        order.status = OrderStatus.CANCELLED
        self.s.commit()
        return order

    def reschedule(self, order_id: int, new_date: date) -> Order:
        """A failed or cancelled order is re-delivered as a new order, so the
        failed attempt stays on record (Order 1 -- 0..1 RouteStop)."""
        old = self.orders.find_by_id(order_id)
        if old is None:
            raise NotFound("Order not found.")
        if old.status not in (OrderStatus.FAILED, OrderStatus.CANCELLED):
            raise Conflict("Only failed or cancelled orders can be rescheduled.")
        if "Rescheduled as" in (old.notes or ""):
            raise Conflict(f"{old.reference} has already been rescheduled.")
        base = old.reference.split("/")[0]
        k = 2
        while self.orders.find_by_reference(f"{base}/{k}"):
            k += 1
        new = Order(
            reference=f"{base}/{k}",
            customer=old.customer,
            order_date=new_date,
            demand=old.demand,
            window_start=old.window_start,
            window_end=old.window_end,
            service_duration=old.service_duration,
            priority=old.priority,
            notes=(f"Re-delivery of {old.reference}. " + old.notes)[:2000],
            status=OrderStatus.PENDING,
        )
        self.orders.save(new)
        old.notes = (f"Rescheduled as {new.reference}. " + (old.notes or "")).strip()[:2000]
        self.s.commit()
        return new


def _date(v: str) -> date:
    """Delivery date from the CSV: YYYY-MM-DD (ISO 8601) only, with a clear message."""
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise ServiceError(f"delivery date '{v}' must be written as YYYY-MM-DD")


def _num(v: str, what: str) -> float:
    """Parse a CSV number; reject NaN/infinity and negative demand.
    A decimal comma (12,5) is accepted when there is no decimal point."""
    if "," in v and "." not in v:
        v = v.replace(",", ".")
    try:
        x = float(v)
    except ValueError:
        raise ServiceError(f"{what} is not a number")
    if math.isnan(x) or math.isinf(x):
        raise ServiceError(f"{what} is not a number")
    if what in ("demand",) and x < 0:
        raise ServiceError(f"{what} is negative")
    return x


def _int(v: str, what: str) -> int:
    """Parse a CSV whole number; reject negatives (except priority)."""
    x = _num(v, what)
    if x < 0 and what != "priority":
        raise ServiceError(f"{what} is negative")
    if x != int(x):
        raise ServiceError(f"{what} must be a whole number")
    return int(x)
