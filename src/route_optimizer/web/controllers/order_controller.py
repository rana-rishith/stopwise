"""OrderController (Class Diagram 3) - SRS 4.1 Stop and Order Import.

Keywords and short forms used in this file
------------------------------------------
CSV        : comma-separated values - spreadsheet import/export format
UTF-8      : standard Unicode text encoding (REQ-1)
geocoding  : turning an address into latitude/longitude
TW         : time window - earliest and latest time service may start at a stop
PRG        : post/redirect/get - after a form post, redirect so a refresh does not resubmit
controller : web route handler: reads the request, calls a service, renders or redirects
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from datetime import date as Date

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from route_optimizer.models import OrderStatus, User
from route_optimizer.repositories import CustomerRepository, OrderRepository
from route_optimizer.services import CSV_TEMPLATE_HEADER, OrderInput, OrderService, ServiceError, make_geocoder
from route_optimizer.web.controllers._common import attempt, back, day_param, opt_float, opt_int
from route_optimizer.web.deps import flash, get_db, render, requires

router = APIRouter(include_in_schema=False)


def geocode_in_background(app) -> None:
    """REQ-4: resolve addresses after the import response is sent."""
    session = app.state.db.SessionLocal()
    try:
        OrderService(session, app.state.settings).geocode_pending(make_geocoder(app.state.settings))
    finally:
        session.close()


@router.get("/orders")
def list_orders(
    request: Request,
    date: str | None = None,
    status: str = "",
    q: str = "",
    all_dates: int = 0,
    user: User = Depends(requires("orders.view")),
    db: Session = Depends(get_db),
):
    """Order list with date/status/text filters."""
    d = day_param(request, date)
    st = OrderStatus(status) if status in OrderStatus.__members__ else None
    orders = OrderRepository(db).search(None if all_dates else d, st, q.strip())
    return render(request, "orders/list.html", orders=orders, day=d, status=status, q=q, all_dates=all_dates, statuses=list(OrderStatus))


def _form_input(form, day) -> OrderInput:
    """Build an OrderInput from the submitted HTML form."""
    return OrderInput(
        reference=form.get("reference", ""),
        recipient_name=form.get("recipient_name", ""),
        address=form.get("address", ""),
        demand=opt_float(form.get("demand")) if form.get("demand") else -1,
        service_duration=opt_int(form.get("service_duration")) or 0,
        window_start=form.get("window_start", ""),
        window_end=form.get("window_end", ""),
        order_date=Date.fromisoformat(form.get("order_date")) if form.get("order_date") else day,
        latitude=opt_float(form.get("latitude")),
        longitude=opt_float(form.get("longitude")),
        priority=opt_int(form.get("priority")) or 0,
        notes=form.get("notes", ""),
        phone=form.get("phone", ""),
        customer_id=opt_int(form.get("customer_id")),
    )


@router.get("/orders/new")
def new_order(request: Request, date: str | None = None, user: User = Depends(requires("orders.edit")), db: Session = Depends(get_db)):
    """Blank order form."""
    return render(request, "orders/form.html", order=None, day=day_param(request, date), customers=CustomerRepository(db).find_all())


@router.post("/orders/new")
async def create_order(
    request: Request, bg: BackgroundTasks, user: User = Depends(requires("orders.edit")), db: Session = Depends(get_db)
):
    """Create an order from the form; queue geocoding if it has no coordinates."""
    form = await request.form()
    try:
        data = _form_input(form, day_param(request, form.get("order_date")))
        order = OrderService(db, request.app.state.settings).create_order(data)
    except (ServiceError, ValueError) as exc:
        flash(request, getattr(exc, "message", str(exc)), "error")
        return render(request, "orders/form.html", order=None, values=dict(form), day=day_param(request, form.get("order_date")),
                      customers=CustomerRepository(db).find_all(), status_code=400)
    if order.customer.geocode_status.value == "PENDING":
        bg.add_task(geocode_in_background, request.app)
    flash(request, f"Order {order.reference} created.", "ok")
    return back(f"/orders?date={order.order_date.isoformat()}")


@router.get("/orders/{order_id}/edit")
def edit_order(request: Request, order_id: int, user: User = Depends(requires("orders.edit")), db: Session = Depends(get_db)):
    """Order form pre-filled for editing."""
    order = OrderRepository(db).find_by_id(order_id)
    if order is None:
        raise ServiceError("Order not found.")
    return render(request, "orders/form.html", order=order, day=order.order_date, customers=[])


@router.post("/orders/{order_id}/edit")
async def update_order(request: Request, order_id: int, user: User = Depends(requires("orders.edit")), db: Session = Depends(get_db)):
    """Save edits to an order that is not yet approved/dispatched (REQ-6)."""
    form = await request.form()
    svc = OrderService(db, request.app.state.settings)

    def run():
        """Keep the order's customer and apply the edited delivery fields."""
        data = _form_input(form, day_param(request, form.get("order_date")))
        data.customer_id = svc.orders.find_by_id(order_id).customer_id if svc.orders.find_by_id(order_id) else None
        return svc.update_order(order_id, data)

    return attempt(request, run, "Order updated.", fail_url=f"/orders/{order_id}/edit", ok_url=f"/orders?date={form.get('order_date', '')}")


@router.post("/orders/{order_id}/delete")
def delete_order(request: Request, order_id: int, user: User = Depends(requires("orders.edit")), db: Session = Depends(get_db)):
    """Delete an order that is not yet approved/dispatched (REQ-6)."""
    return attempt(request, lambda: OrderService(db, request.app.state.settings).delete_order(order_id), "Order deleted.", ok_url="/orders")


@router.post("/orders/{order_id}/cancel")
def cancel_order(request: Request, order_id: int, user: User = Depends(requires("orders.edit")), db: Session = Depends(get_db)):
    """Cancel a pending or failed order."""
    return attempt(request, lambda: OrderService(db, request.app.state.settings).cancel(order_id), "Order cancelled.", ok_url="/orders")


@router.post("/orders/{order_id}/reschedule")
def reschedule_order(
    request: Request, order_id: int, new_date: str = Form(...), user: User = Depends(requires("orders.edit")), db: Session = Depends(get_db)
):
    """Create a re-delivery order on a new date for a failed/cancelled one."""
    def run():
        """Parse the date and call the service."""
        return OrderService(db, request.app.state.settings).reschedule(order_id, Date.fromisoformat(new_date))

    return attempt(request, run, lambda o: f"Re-delivery created as {o.reference} for {o.order_date}.", ok_url=f"/orders?date={new_date}")


@router.get("/orders/import")
def import_form(request: Request, date: str | None = None, user: User = Depends(requires("orders.edit"))):
    """CSV import page with the column list (REQ-1)."""
    return render(request, "orders/import.html", day=day_param(request, date), report=None, header=CSV_TEMPLATE_HEADER)


@router.get("/orders/import/template.csv")
def import_template(user: User = Depends(requires("orders.view"))):
    """Download an example CSV with the expected header."""
    body = ",".join(CSV_TEMPLATE_HEADER) + "\nSTOP-001,Asha Gupta,\"12 MI Road, Jaipur\",25,10,09:00,12:00,,,,,Ring twice\n"
    return PlainTextResponse(body, media_type="text/csv", headers={"Content-Disposition": "attachment; filename=stops-template.csv"})


@router.post("/orders/import")
async def import_csv(
    request: Request,
    bg: BackgroundTasks,
    file: UploadFile = File(...),
    date: str = Form(""),
    user: User = Depends(requires("orders.edit")),
    db: Session = Depends(get_db),
):
    """Validate and import a CSV; show accepted/rejected rows (REQ-1..3)."""
    d = day_param(request, date)
    raw = await file.read(5 * 1024 * 1024 + 1)
    try:
        if len(raw) > 5 * 1024 * 1024:
            raise ServiceError("The file is larger than 5 MB.")
        report = OrderService(db, request.app.state.settings).import_csv(raw, d)
    except ServiceError as exc:
        flash(request, exc.message, "error")
        return back(f"/orders/import?date={d.isoformat()}")
    if report.needs_geocoding:
        bg.add_task(geocode_in_background, request.app)
    return render(request, "orders/import.html", day=d, report=report, header=CSV_TEMPLATE_HEADER)


@router.get("/orders/unresolved")
def unresolved(request: Request, user: User = Depends(requires("orders.view")), db: Session = Depends(get_db)):
    """Addresses that could not be located, with a map to place them (REQ-5)."""
    return render(request, "orders/unresolved.html", customers=CustomerRepository(db).find_unresolved())


@router.post("/customers/{customer_id}/location")
def set_location(
    request: Request,
    customer_id: int,
    latitude: str = Form(""),
    longitude: str = Form(""),
    user: User = Depends(requires("orders.edit")),
    db: Session = Depends(get_db),
):
    """Save coordinates picked on the map for a customer (REQ-5)."""
    def run():
        """Validate both coordinates were given and call the service."""
        lat, lng = opt_float(latitude), opt_float(longitude)
        if lat is None or lng is None:
            raise ServiceError("Click the map or enter both coordinates.")
        return OrderService(db, request.app.state.settings).set_location(customer_id, lat, lng)

    return attempt(request, run, "Location saved.", ok_url="/orders/unresolved")


@router.post("/customers/{customer_id}/address")
def correct_address(
    request: Request, customer_id: int, bg: BackgroundTasks, address: str = Form(""),
    user: User = Depends(requires("orders.edit")), db: Session = Depends(get_db),
):
    """Save a corrected address and geocode it again in the background."""
    resp = attempt(request, lambda: OrderService(db, request.app.state.settings).correct_address(customer_id, address),
                   "Address saved; locating it now.", ok_url="/orders/unresolved")
    bg.add_task(geocode_in_background, request.app)
    resp.background = bg
    return resp
