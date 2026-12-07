"""Demo data: a Jaipur depot, four vehicles, four drivers, one account per
role, and two days of orders.

Recipient names and coordinates are synthetic (random points around the
depot); they are not real businesses or addresses.

Keywords and short forms used in this file
------------------------------------------
depot    : node 0; every route starts and ends there
TW       : time window - earliest and latest time service may start at a stop
capacity : maximum load (kg) a vehicle may carry on one route
shift    : maximum route duration of a vehicle, from leaving to returning to the depot
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import random
from datetime import date, time, timedelta

from sqlalchemy.orm import Session

from route_optimizer.core.security import hash_password
from route_optimizer.models import Customer, Depot, Driver, GeocodeStatus, Order, OrderStatus, RoleType, User, Vehicle
from route_optimizer.optimizer.instances import JAIPUR_DEPOT, random_points

LOCALITIES = [
    "Malviya Nagar", "Vaishali Nagar", "Mansarovar", "C-Scheme", "Raja Park", "Jagatpura", "Sodala",
    "Bani Park", "Tonk Road", "Sanganer", "Pratap Nagar", "Jhotwara", "Shastri Nagar", "Adarsh Nagar",
    "Civil Lines", "Durgapura", "Gopalpura", "Nirman Nagar", "Vidhyadhar Nagar", "Bapu Nagar",
    "Lal Kothi", "Sitapura", "Muralipura", "Ajmer Road", "Tilak Nagar", "Ashok Nagar", "Shyam Nagar",
    "Jawahar Nagar", "Triveni Nagar", "Khatipura",
]
KINDS = ["General Store", "Pharmacy", "Kirana", "Bakery", "Electronics", "Stationers", "Clinic", "Cafe"]

# Demo credentials (change them after the first sign-in). Passwords meet the length rule.
DEMO_ACCOUNTS = [
    ("admin@routeoptimizer.local", "Admin@Route2026", RoleType.ADMINISTRATOR, "System Administrator"),
    ("dispatcher@routeoptimizer.local", "Dispatch@Route2026", RoleType.DISPATCHER, "Priya Sharma"),
    ("manager@routeoptimizer.local", "Manager@Route2026", RoleType.OPERATIONS_MANAGER, "Rohit Verma"),
]
DEMO_DRIVERS = [
    ("driver1@routeoptimizer.local", "Arjun Meena", "+91 00000 00001"),
    ("driver2@routeoptimizer.local", "Kavita Rathore", "+91 00000 00002"),
    ("driver3@routeoptimizer.local", "Imran Khan", "+91 00000 00003"),
    ("driver4@routeoptimizer.local", "Suresh Yadav", "+91 00000 00004"),
]
DRIVER_PASSWORD = "Driver@Route2026"


def seed_demo(session: Session, day: date | None = None, n_customers: int = 45, fast_hash: bool = False) -> dict:
    """Load demo users, depot, fleet, customers and two days of orders into an empty database."""
    if session.query(User).count():
        return {"skipped": True}
    day = day or date.today()
    n = 2**10 if fast_hash else 2**14

    for email, pw, role, name in DEMO_ACCOUNTS:
        session.add(User(username=email.split("@")[0], email=email, full_name=name, password_hash=hash_password(pw, n), role=role))
    for email, name, phone in DEMO_DRIVERS:
        user = User(username=email.split("@")[0], email=email, full_name=name, password_hash=hash_password(DRIVER_PASSWORD, n), role=RoleType.DRIVER)
        session.add(user)
        session.flush()
        session.add(Driver(user_id=user.id, name=name, contact_number=phone, license_no=f"RJ14-2019-{user.id:07d}"))

    depot = Depot(
        name="Route Optimizer Central Depot",
        address="MI Road, Jaipur, Rajasthan",
        latitude=JAIPUR_DEPOT.lat,
        longitude=JAIPUR_DEPOT.lng,
        open_time=time(7, 0),
        close_time=time(20, 0),
    )
    session.add(depot)
    session.flush()
    for reg, vtype, cap in [
        ("RJ14-GA-1001", "Small van", 500),
        ("RJ14-GA-1002", "Small van", 500),
        ("RJ14-GB-2001", "Medium van", 800),
        ("RJ14-GC-3001", "Light truck", 1000),
    ]:
        session.add(Vehicle(depot_id=depot.id, reg_number=reg, vehicle_type=vtype, capacity=cap, max_shift_duration=540))

    rng = random.Random(2026)
    customers = []
    for k, p in enumerate(random_points(n_customers, seed=2026, radius_km=11.0)):
        loc = LOCALITIES[k % len(LOCALITIES)]
        c = Customer(
            name=f"{loc} {KINDS[rng.randrange(len(KINDS))]} #{k + 1:02d}",
            address=f"Plot {rng.randint(1, 250)}, {loc}, Jaipur",
            phone=f"+91 00000 {rng.randint(10_000, 99_999)}",  # starts with 0, so it can never be a real Indian mobile number
            latitude=p.lat,
            longitude=p.lng,
            geocode_status=GeocodeStatus.RESOLVED,
            geocode_confidence=1.0,
        )
        session.add(c)
        customers.append(c)
    session.flush()

    windows = [(9, 12), (11, 14), (13, 17), (15, 18), (9, 18), (9, 18)]
    count = 0
    for offset, how_many in [(0, 34), (1, 28)]:
        d = day + timedelta(days=offset)
        for c in rng.sample(customers, how_many):
            ws, we = windows[rng.randrange(len(windows))]
            count += 1
            session.add(
                Order(
                    reference=f"ORD-{count:05d}",
                    customer_id=c.id,
                    order_date=d,
                    demand=float(rng.choice([15, 20, 25, 30, 40, 50, 60, 75, 90])),
                    service_duration=rng.choice([5, 8, 10, 12, 15]),
                    window_start=time(ws),
                    window_end=time(we),
                    priority=0,
                    status=OrderStatus.PENDING,
                )
            )
    session.commit()
    return {"skipped": False, "orders": count, "customers": len(customers), "day": day.isoformat()}
