"""Regression tests for the issues found in the deep review."""

from __future__ import annotations

import re
from datetime import date, timedelta

from fastapi.testclient import TestClient

from route_optimizer.models import Customer, Order, OrderStatus, Route, RouteStatus
from route_optimizer.services import OrderInput, OrderService, RoutePlanningService
from route_optimizer.services.report_service import _cell
from tests.conftest import ADMIN, DAY, DISPATCHER, login


def test_cookie_useless_after_sign_out(client, app):
    login(client, ADMIN)
    cookie = client.cookies.get("ro_session")
    tok = re.search(r'name="csrf" value="([^"]+)"', client.get("/").text).group(1)
    client.post("/logout", data={"csrf": tok})
    thief = TestClient(app)
    thief.cookies.set("ro_session", cookie)
    r = thief.get("/admin/users", follow_redirects=False)
    assert r.status_code == 303 and "/login" in r.headers["location"]  # SEC-4


def test_bearer_token_useless_after_sign_out(client, app):
    token = client.post("/api/v1/auth/token", json={"email": ADMIN[0], "password": ADMIN[1]}).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    api = TestClient(app)
    assert api.get("/api/v1/me", headers=h).status_code == 200
    login(client, ADMIN)
    tok = re.search(r'name="csrf" value="([^"]+)"', client.get("/").text).group(1)
    client.post("/logout", data={"csrf": tok})
    assert api.get("/api/v1/me", headers=h).status_code == 401  # SEC-4


def test_login_rejects_backslash_redirect(client):
    tok = re.search(r'name="csrf" value="([^"]+)"', client.get("/login").text).group(1)
    r = client.post("/login", data={"email": DISPATCHER[0], "password": DISPATCHER[1], "next": r"/\evil.example", "csrf": tok},
                    follow_redirects=False)
    assert r.headers["location"] == "/"


def test_junk_bearer_does_not_skip_csrf(client):
    login(client, ADMIN)
    r = client.post("/admin/users", data={"email": "x@y.io", "full_name": "X", "role": "ADMINISTRATOR", "password": "x" * 14},
                    headers={"Authorization": "Bearer junk"})
    assert r.status_code == 401


def test_upload_size_limit(client):
    login(client, DISPATCHER)
    r = client.post("/orders/import", files={"file": ("big.csv", b"a" * (9 * 1024 * 1024), "text/csv")})
    assert r.status_code == 413


def test_security_headers(client):
    r = client.get("/login")
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_csv_formula_guard():
    assert _cell('=HYPERLINK("x")') == "'=HYPERLINK(\"x\")" and _cell("Ravi") == "Ravi" and _cell(None) == ""


def test_new_coordinates_create_a_new_customer(session, settings):
    c = session.query(Customer).first()
    old = (c.latitude, c.longitude)
    o = OrderService(session, settings).create_order(
        OrderInput(c.name, c.address, 10, 5, "09:00", "12:00", DAY + timedelta(days=3), latitude=12.97, longitude=77.59)
    )
    session.refresh(c)
    assert (c.latitude, c.longitude) == old and o.customer_id != c.id


def test_date_change_takes_order_off_its_route(session, settings):
    RoutePlanningService(session, settings).plan_day(DAY, engine="native", time_limit_s=2)
    order = session.query(Order).filter_by(status=OrderStatus.PLANNED).first()
    svc = OrderService(session, settings)
    data = OrderInput("", "", order.demand, order.service_duration, order.window_start, order.window_end,
                      DAY + timedelta(days=5), customer_id=order.customer_id)
    svc.update_order(order.id, data)
    session.refresh(order)
    assert order.status == OrderStatus.PENDING and order.route_stop is None
    assert all(r.stops for r in session.query(Route).filter_by(route_date=DAY))  # no empty routes left


def test_future_plan_is_not_at_risk(client, db):
    """A plan for a later day is judged by its ETAs, not by today's clock (REQ-44)."""
    login(client, DISPATCHER)
    future = date.today() + timedelta(days=30)  # must stay in the future whenever the suite runs
    with db.SessionLocal() as s:
        for o in s.query(Order).filter_by(order_date=DAY):
            o.order_date = future
        s.commit()
        RoutePlanningService(s, client.app.state.settings).plan_day(future, engine="native", time_limit_s=2)
        for r in s.query(Route).filter_by(route_date=future):
            r.status = RouteStatus.DISPATCHED
        s.commit()
    rows = client.get(f"/api/v1/board/{future}").json()
    assert rows and all(not row["at_risk"] for row in rows)
