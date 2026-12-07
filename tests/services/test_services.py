"""Service-layer rules that are easier to check without HTTP."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from route_optimizer.core.security import hash_password, verify_password
from route_optimizer.integrations import google_maps as maps
from route_optimizer.models import Customer, GeocodeStatus, Order, RoleType, Route, StopStatus, User
from route_optimizer.services import (
    DispatchService,
    GeocodeResult,
    OrderInput,
    OrderService,
    PodService,
    RoutePlanningService,
    ServiceError,
)
from tests.conftest import DAY


class FakeGeocoder:
    def __init__(self, table):
        self.table = table

    def geocode(self, address):
        return self.table.get(address)


def test_geocoding_threshold(session, settings):
    svc = OrderService(session, settings)
    a = svc.create_order(OrderInput("Shop A", "Exact Street 1", 10, 5, "09:00", "12:00", DAY))
    b = svc.create_order(OrderInput("Shop B", "Somewhere vague", 10, 5, "09:00", "12:00", DAY))
    assert a.customer.geocode_status == GeocodeStatus.PENDING
    geo = FakeGeocoder({"Exact Street 1": GeocodeResult(26.9, 75.8, 1.0), "Somewhere vague": GeocodeResult(26.9, 75.8, 0.3)})
    assert svc.geocode_pending(geo) == 1
    session.refresh(a.customer)
    session.refresh(b.customer)
    assert a.customer.geocode_status == GeocodeStatus.RESOLVED  # REQ-4
    assert b.customer.geocode_status == GeocodeStatus.UNRESOLVED and b.customer.geocode_confidence == 0.3
    # REQ-5: excluded from planning until placed on the map
    planner = RoutePlanningService(session, settings)
    assert planner.capacity_check(DAY).unresolved == 1
    svc.set_location(b.customer.id, 26.95, 75.81)
    assert planner.capacity_check(DAY).unresolved == 0


def test_order_validation_messages(session, settings):
    svc = OrderService(session, settings)
    with pytest.raises(ServiceError, match="later than"):
        svc.create_order(OrderInput("X", "Y", 1, 5, "13:00", "12:00", DAY, latitude=26.9, longitude=75.8))
    with pytest.raises(ServiceError, match="zero or more"):
        svc.create_order(OrderInput("X", "Y", -1, 5, "09:00", "12:00", DAY))
    with pytest.raises(ServiceError, match="both latitude and longitude"):
        svc.create_order(OrderInput("X", "Y", 1, 5, "09:00", "12:00", DAY, latitude=26.9))
    o = svc.create_order(OrderInput("X", "Y", 1, 5, "09:00", "12:00", DAY, reference="DUP-1", latitude=26.9, longitude=75.8))
    with pytest.raises(ServiceError, match="already exists"):
        svc.create_order(OrderInput("X", "Y", 1, 5, "09:00", "12:00", DAY, reference="DUP-1", latitude=26.9, longitude=75.8))
    assert o.window_start == time(9, 0)


def test_failed_order_reschedule_keeps_history(session, settings):
    svc = OrderService(session, settings)
    o = session.query(Order).filter_by(order_date=DAY).first()
    with pytest.raises(ServiceError):
        svc.reschedule(o.id, DAY + timedelta(days=2))  # still pending
    svc.cancel(o.id)
    new = svc.reschedule(o.id, DAY + timedelta(days=2))
    assert new.reference == f"{o.reference}/2" and new.status.value == "PENDING" and new.order_date == DAY + timedelta(days=2)


def test_eta_recomputed_when_driver_is_late(session, settings):
    planner = RoutePlanningService(session, settings)
    planner.plan_day(DAY, engine="native", time_limit_s=2)
    route = session.query(Route).filter_by(route_date=DAY).first()
    for r in session.query(Route).filter_by(route_date=DAY):
        r.driver_id = None
    session.commit()
    disp = session.query(User).filter_by(role=RoleType.DISPATCHER).first()
    drivers = session.query(User).filter_by(role=RoleType.DRIVER).all()
    ds = DispatchService(session, settings)
    for r, u in zip(session.query(Route).filter_by(route_date=DAY).all(), drivers, strict=False):
        ds.assign(r.id, u.driver.id)
    planner.approve(DAY, disp)
    ds.release(DAY, disp)
    session.refresh(route)
    driver_user = route.driver.user
    first, second = route.stops[0], route.stops[1]
    planned_second = second.eta
    # Complete the first stop 90 minutes after its planned departure.
    late = datetime.combine(DAY, first.est_departure_time, tzinfo=timezone.utc) + timedelta(minutes=90)
    late = late.replace(tzinfo=None)
    from zoneinfo import ZoneInfo

    late = late.replace(tzinfo=ZoneInfo(settings.timezone))
    ds._when = lambda recorded_at: late  # treat the test clock as "now"
    ds.mark_delivered(first.id, driver_user)
    session.refresh(second)
    assert second.eta > planned_second  # REQ-43/44: ETAs follow reality
    assert first.status == StopStatus.DELIVERED


def test_pod_rejects_bad_files(session, settings):
    planner = RoutePlanningService(session, settings)
    planner.plan_day(DAY, engine="native", time_limit_s=2)
    admin = session.query(User).filter_by(role=RoleType.ADMINISTRATOR).first()
    ds = DispatchService(session, settings)
    drivers = session.query(User).filter_by(role=RoleType.DRIVER).all()
    for r, u in zip(session.query(Route).filter_by(route_date=DAY).all(), drivers, strict=False):
        ds.assign(r.id, u.driver.id)
    planner.approve(DAY, admin)
    ds.release(DAY, admin)
    stop = session.query(Route).filter_by(route_date=DAY).first().stops[0]
    pods = PodService(session, settings)
    with pytest.raises(ServiceError, match="after the stop is marked delivered"):
        pods.store(stop.id, admin, "Name")
    ds.mark_delivered(stop.id, admin)  # BR-6: administrator on the driver's behalf
    with pytest.raises(ServiceError, match="JPEG or PNG"):
        pods.store(stop.id, admin, "Name", photos=[b"GIF89a...."])
    with pytest.raises(ServiceError, match="1 MB"):
        pods.store(stop.id, admin, "Name", photos=[b"\xff\xd8\xff" + b"0" * (settings.max_photo_bytes + 1)])
    with pytest.raises(ServiceError, match="at most three"):
        pods.store(stop.id, admin, "Name", photos=[b"\xff\xd8\xff1"] * 4)
    with pytest.raises(ServiceError, match="100 characters"):
        pods.store(stop.id, admin, "N" * 101)
    pod = pods.store(stop.id, admin, "Name", photos=[b"\xff\xd8\xff1"])
    assert len(pod.photos) == 1 and (settings.upload_dir / str(stop.id) / pod.photos[0]).is_file()
    pods.delete(stop.id, admin, "test")
    assert not (settings.upload_dir / str(stop.id)).exists()


def test_google_maps_legs_respect_mobile_limit():
    depot = (26.9, 75.8)
    stops = [(26.9 + k / 100, 75.8) for k in range(1, 8)]  # 7 stops
    legs = maps.route_legs(depot, stops)
    # depot + 7 + depot = 9 points; each leg covers up to 5 points sharing ends
    assert len(legs) == 2
    for leg in legs:
        q = parse_qs(urlparse(leg.url).query)
        assert q["api"] == ["1"]
        assert len(q.get("waypoints", [""])[0].split("|")) <= 3
    first = parse_qs(urlparse(legs[0].url).query)
    second = parse_qs(urlparse(legs[1].url).query)
    assert first["destination"] == second["origin"]  # chained
    assert parse_qs(urlparse(legs[-1].url).query)["destination"] == ["26.900000,75.800000"]
    assert "dir_action=navigate" in maps.navigate_to(26.9, 75.8)


def test_password_hash_roundtrip():
    h = hash_password("correct horse battery", n=2**10)
    assert h.startswith("scrypt$") and verify_password("correct horse battery", h)
    assert not verify_password("wrong", h) and not verify_password("x", "garbage")


def test_customer_unresolved_without_coordinates(session):
    c = Customer(name="n", address="a", geocode_status=GeocodeStatus.RESOLVED)
    assert not c.is_resolved


def test_cli_create_admin_creates_once_and_refuses_duplicate(tmp_path, monkeypatch, capsys):
    from route_optimizer.cli.main import main
    from route_optimizer.core.config import get_settings
    from route_optimizer.core.db import Database

    monkeypatch.setenv("RO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RO_DATABASE_URL", "sqlite:///" + (tmp_path / "ro.db").as_posix())
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "Long-enough-pass1")
    main(["create-admin", "--email", "Boss@Example.com"])
    assert "Administrator created: boss@example.com" in capsys.readouterr().out

    with Database(get_settings().database_url).SessionLocal() as s:
        user = s.query(User).filter_by(email="boss@example.com").one()
        assert user.role == RoleType.ADMINISTRATOR
        assert verify_password("Long-enough-pass1", user.password_hash)
    assert '"account_created"' in (tmp_path / "audit.log").read_text(encoding="utf-8")

    with pytest.raises(SystemExit, match="already exists"):
        main(["create-admin", "--email", "boss@example.com"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "short")
    with pytest.raises(SystemExit, match="at least"):
        main(["create-admin", "--email", "other@example.com"])
