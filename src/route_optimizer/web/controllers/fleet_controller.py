"""FleetController - SRS 4.2 Fleet, Depot and Driver Management.

Keywords and short forms used in this file
------------------------------------------
capacity   : maximum load (kg) a vehicle may carry on one route
shift      : maximum route duration of a vehicle, from leaving to returning to the depot
depot      : node 0; every route starts and ends there
controller : web route handler: reads the request, calls a service, renders or redirects
PRG        : post/redirect/get - after a form post, redirect so a refresh does not resubmit
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from route_optimizer.models import RecordStatus, User
from route_optimizer.repositories import DepotRepository, DriverRepository, VehicleRepository
from route_optimizer.services import FleetService, ServiceError, make_geocoder
from route_optimizer.web.controllers._common import attempt, opt_float, opt_int
from route_optimizer.web.deps import get_db, render, requires

router = APIRouter(include_in_schema=False)


@router.get("/fleet")
def fleet(request: Request, edit: int | None = None, user: User = Depends(requires("fleet.view")), db: Session = Depends(get_db)):
    """Fleet page: vehicles, drivers and the depot (REQ-7..11)."""
    vehicles = VehicleRepository(db).find_all()
    return render(
        request,
        "fleet/index.html",
        depot=DepotRepository(db).find_default(),
        vehicles=vehicles,
        drivers=DriverRepository(db).find_all(),
        editing=next((v for v in vehicles if v.id == edit), None),
        statuses=list(RecordStatus),
    )


@router.post("/fleet/depot")
def save_depot(
    request: Request,
    name: str = Form(""),
    address: str = Form(""),
    open_time: str = Form("07:00"),
    close_time: str = Form("20:00"),
    latitude: str = Form(""),
    longitude: str = Form(""),
    user: User = Depends(requires("fleet.edit")),
    db: Session = Depends(get_db),
):
    """Create or update the single depot (CON-5 single depot)."""
    s = request.app.state.settings
    return attempt(
        request,
        lambda: FleetService(db, s).save_depot(name, address, open_time, close_time, opt_float(latitude), opt_float(longitude), make_geocoder(s)),
        "Depot saved.",
        ok_url="/fleet",
    )


@router.post("/fleet/vehicles")
def save_vehicle(
    request: Request,
    reg_number: str = Form(""),
    capacity: str = Form(""),
    max_shift_hours: str = Form(""),
    vehicle_type: str = Form("Van"),
    vehicle_id: str = Form(""),
    user: User = Depends(requires("fleet.edit")),
    db: Session = Depends(get_db),
):
    """Add or edit a vehicle (registration, capacity, shift length)."""
    def run():
        """Convert the shift length from hours to minutes and call the service."""
        hours = opt_float(max_shift_hours)
        if hours is None:
            raise ServiceError("Shift length is required.")
        return FleetService(db, request.app.state.settings).save_vehicle(
            reg_number, opt_float(capacity) or 0, int(round(hours * 60)), vehicle_type, opt_int(vehicle_id)
        )

    return attempt(request, run, lambda v: f"Vehicle {v.reg_number} saved.", ok_url="/fleet")


@router.post("/fleet/vehicles/{vehicle_id}/status")
def vehicle_status(
    request: Request, vehicle_id: int, status: str = Form(...), user: User = Depends(requires("fleet.edit")), db: Session = Depends(get_db)
):
    """Set a vehicle Active / Unavailable / Inactive (REQ-9)."""
    return attempt(
        request,
        lambda: FleetService(db, request.app.state.settings).set_vehicle_status(vehicle_id, RecordStatus(status)),
        "Vehicle status updated.",
        ok_url="/fleet",
    )


@router.post("/fleet/vehicles/{vehicle_id}/delete")
def vehicle_delete(request: Request, vehicle_id: int, user: User = Depends(requires("fleet.edit")), db: Session = Depends(get_db)):
    """Delete a vehicle that no plan uses (REQ-11)."""
    return attempt(request, lambda: FleetService(db, request.app.state.settings).delete_vehicle(vehicle_id), "Vehicle deleted.", ok_url="/fleet")


@router.post("/fleet/drivers/{driver_id}")
def driver_save(
    request: Request,
    driver_id: int,
    name: str = Form(""),
    license_no: str = Form(""),
    contact_number: str = Form(""),
    user: User = Depends(requires("fleet.edit")),
    db: Session = Depends(get_db),
):
    """Edit a driver's name, licence and contact number."""
    return attempt(
        request,
        lambda: FleetService(db, request.app.state.settings).save_driver(driver_id, name, license_no, contact_number),
        "Driver saved.",
        ok_url="/fleet#drivers",
    )


@router.post("/fleet/drivers/{driver_id}/status")
def driver_status(
    request: Request, driver_id: int, status: str = Form(...), user: User = Depends(requires("fleet.edit")), db: Session = Depends(get_db)
):
    """Set a driver Active / Unavailable / Inactive."""
    return attempt(
        request,
        lambda: FleetService(db, request.app.state.settings).set_driver_status(driver_id, RecordStatus(status)),
        "Driver status updated.",
        ok_url="/fleet#drivers",
    )


@router.post("/fleet/drivers/{driver_id}/delete")
def driver_delete(request: Request, driver_id: int, user: User = Depends(requires("fleet.edit")), db: Session = Depends(get_db)):
    """Delete a driver that no plan uses (REQ-11)."""
    return attempt(request, lambda: FleetService(db, request.app.state.settings).delete_driver(driver_id), "Driver deleted.", ok_url="/fleet#drivers")
