"""FleetService - SRS 4.2 Fleet, Depot and Driver Management.

REQ-7  one depot with address, coordinates, opening and closing time
REQ-8  vehicles with registration, capacity and shift length; deactivate
REQ-9  mark a vehicle unavailable so planning leaves it out
REQ-11 vehicles and drivers used by any plan are deactivated, not deleted

Keywords and short forms used in this file
------------------------------------------
depot     : node 0; every route starts and ends there
capacity  : maximum load (kg) a vehicle may carry on one route
shift     : maximum route duration of a vehicle, from leaving to returning to the depot
geocoding : turning an address into latitude/longitude
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from route_optimizer.core.config import Settings
from route_optimizer.core.timeutil import parse_hhmm
from route_optimizer.integrations.geocoding import Geocoder
from route_optimizer.models import Depot, Driver, RecordStatus, Vehicle
from route_optimizer.repositories import DepotRepository, DriverRepository, VehicleRepository
from route_optimizer.services.errors import Conflict, NotFound, ServiceError


class FleetService:
    def __init__(self, session: Session, settings: Settings):
        """Bind repositories to the session."""
        self.s = session
        self.settings = settings
        self.depots = DepotRepository(session)
        self.vehicles = VehicleRepository(session)
        self.drivers = DriverRepository(session)

    def save_depot(
        self,
        name: str,
        address: str,
        open_hhmm: str,
        close_hhmm: str,
        lat: float | None = None,
        lng: float | None = None,
        geocoder: Geocoder | None = None,
    ) -> Depot:
        """Validate hours and coordinates (geocoding the address if needed), then save."""
        name, address = (name or "").strip(), (address or "").strip()
        if not name or not address:
            raise ServiceError("Depot name and address are required.")
        open_t, close_t = parse_hhmm(open_hhmm), parse_hhmm(close_hhmm)
        if close_t <= open_t:
            raise ServiceError("Closing time must be after opening time.")
        if lat is None or lng is None:
            hit = geocoder.geocode(address) if geocoder else None
            if hit is None:
                raise ServiceError("The address could not be located. Enter the latitude and longitude, or click the map.")
            lat, lng = hit.lat, hit.lng
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ServiceError("Coordinates are out of range.")
        depot = self.depots.find_default() or Depot(name=name, latitude=lat, longitude=lng)
        depot.name, depot.address = name[:120], address[:255]
        depot.latitude, depot.longitude = lat, lng
        depot.open_time, depot.close_time = open_t, close_t
        self.depots.save(depot)
        self.s.commit()
        return depot

    def save_vehicle(
        self,
        reg_number: str,
        capacity: float,
        max_shift_minutes: int,
        vehicle_type: str = "Van",
        vehicle_id: int | None = None,
    ) -> Vehicle:
        """Validate registration, capacity and shift, then create or update."""
        depot = self.depots.find_default()
        if depot is None:
            raise ServiceError("Create the depot first.")
        reg = (reg_number or "").strip().upper()
        if not reg:
            raise ServiceError("Registration is required.")
        if capacity is None or capacity <= 0:
            raise ServiceError("Capacity must be greater than zero.")
        if max_shift_minutes is None or max_shift_minutes <= 0:
            raise ServiceError("Shift length must be greater than zero.")
        for v in self.vehicles.find_all():
            if v.reg_number == reg and v.id != vehicle_id:
                raise Conflict(f"Vehicle {reg} already exists.")
        if vehicle_id:
            v = self.vehicles.find_by_id(vehicle_id)
            if v is None:
                raise NotFound("Vehicle not found.")
        else:
            v = Vehicle(depot_id=depot.id, reg_number=reg, capacity=capacity)
        v.reg_number, v.capacity, v.max_shift_duration = reg[:32], float(capacity), int(max_shift_minutes)
        v.vehicle_type = (vehicle_type or "Van").strip()[:64]
        self.vehicles.save(v)
        self.s.commit()
        return v

    def set_vehicle_status(self, vehicle_id: int, status: RecordStatus) -> Vehicle:
        """Change a vehicle's status."""
        v = self.vehicles.find_by_id(vehicle_id)
        if v is None:
            raise NotFound("Vehicle not found.")
        v.status = status
        self.s.commit()
        return v

    def delete_vehicle(self, vehicle_id: int) -> None:
        """Delete only if no plan uses it (REQ-11)."""
        if self.vehicles.is_referenced(vehicle_id):
            raise Conflict("This vehicle is used by a plan, so it can only be deactivated (REQ-11).")
        self.vehicles.delete(vehicle_id)
        self.s.commit()

    def save_driver(self, driver_id: int, name: str, license_no: str, contact_number: str) -> Driver:
        """Update a driver's details."""
        d = self.drivers.find_by_id(driver_id)
        if d is None:
            raise NotFound("Driver not found.")
        if not (name or "").strip():
            raise ServiceError("Name is required.")
        d.name, d.license_no, d.contact_number = name.strip()[:120], license_no.strip()[:32], contact_number.strip()[:32]
        self.s.commit()
        return d

    def set_driver_status(self, driver_id: int, status: RecordStatus) -> Driver:
        """Change a driver's status."""
        d = self.drivers.find_by_id(driver_id)
        if d is None:
            raise NotFound("Driver not found.")
        d.status = status
        self.s.commit()
        return d

    def delete_driver(self, driver_id: int) -> None:
        """Delete only if no plan uses it; deactivate the linked account."""
        if self.drivers.is_referenced(driver_id):
            raise Conflict("This driver is on a plan, so they can only be deactivated (REQ-11).")
        d = self.drivers.find_by_id(driver_id)
        if d is None:
            raise NotFound("Driver not found.")
        if d.user is not None:
            d.user.status = RecordStatus.INACTIVE
        self.s.delete(d)
        self.s.commit()
