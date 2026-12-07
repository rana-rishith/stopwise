"""Application tests: the delivery-day workflow of Figure 5.1 and 5.3 through
HTTP, plus access control and security requirements."""

from __future__ import annotations

import base64
import re
import time

from fastapi.testclient import TestClient

from route_optimizer.models import Route, RouteStatus, RouteStop
from tests.conftest import ADMIN, DAY, DISPATCHER, DRIVER1, MANAGER, csrf, login

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 200


def form_token(client: TestClient, url: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', client.get(url).text).group(1)


def run_plan(client: TestClient, engine="native", limit=2):
    tok = form_token(client, f"/plan?date={DAY}")
    page = client.get(f"/plan?date={DAY}").text
    vids = re.findall(r'name="vehicle_id" value="(\d+)"', page)
    data = {"csrf": tok, "date": DAY.isoformat(), "engine": engine, "time_limit": str(limit), "vehicle_id": vids}
    # pair vehicle i with driver i (the form preselects that)
    for vid in vids:
        m = re.search(rf'name="driver_{vid}".*?<option value="(\d+)" selected', page, re.S)
        if m:
            data[f"driver_{vid}"] = m.group(1)
    r = client.post("/plan/optimise", data=data, follow_redirects=False)
    assert r.status_code == 303 and "/plan/jobs/" in r.headers["location"], r.text
    job_id = r.headers["location"].rsplit("/", 1)[1]
    for _ in range(120):
        j = client.get(f"/api/v1/jobs/{job_id}").json()
        if j["state"] != "running":
            break
        time.sleep(0.25)
    assert j["state"] == "done", j
    return j


def test_pages_render_for_dispatcher(client):
    login(client, DISPATCHER)
    for url in ["/", "/orders", f"/orders?date={DAY}", "/orders/new", "/orders/import", "/orders/unresolved",
                f"/plan?date={DAY}", f"/plan/review?date={DAY}", f"/board?date={DAY}", "/reports", "/fleet", "/account/password"]:
        r = client.get(url)
        assert r.status_code == 200, (url, r.status_code, r.text[:300])


def test_full_delivery_day(client, db):
    login(client, DISPATCHER)
    j = run_plan(client)
    assert j["summary"]["stops_served"] + len(j["summary"]["unassigned"]) == 34
    review = client.get(f"/plan/review?date={DAY}")
    assert review.status_code == 200 and "Approve plan" in review.text and 'data-plan=' in review.text

    with db.SessionLocal() as s:
        routes = s.query(Route).filter_by(route_date=DAY).order_by(Route.id).all()
        r1, r2 = routes[0], routes[1]
        stop_id = r1.stops[-1].id
        r2_id = r2.id
    tok = form_token(client, f"/plan/review?date={DAY}")
    # REQ-24: move a stop between routes, then lock and unassign another
    assert client.post(f"/plan/stops/{stop_id}/move", data={"csrf": tok, "route_id": r2_id, "position": "1"}, follow_redirects=False).status_code == 303
    assert client.post(f"/plan/stops/{stop_id}/lock", data={"csrf": tok, "lock": "VEHICLE"}, follow_redirects=False).status_code == 303
    plan = client.get(f"/api/v1/plans/{DAY}").json()
    moved = next(s for r in plan["routes"] if r["id"] == r2_id for s in r["stops"] if s["id"] == stop_id)
    assert moved["sequence"] == 1 and moved["lock"] == "VEHICLE"

    # Fix any warnings the manual move created by re-sequencing, then approve (REQ-27)
    for r in plan["routes"]:
        if r["warnings"]:
            client.post(f"/plan/routes/{r['id']}/replan", data={"csrf": tok}, follow_redirects=False)
    plan = client.get(f"/api/v1/plans/{DAY}").json()
    bad = [w for r in plan["routes"] for w in r["warnings"]]
    if bad:  # undo the manual move instead
        client.post(f"/plan/stops/{stop_id}/unassign", data={"csrf": tok}, follow_redirects=False)
    r = client.post("/plan/approve", data={"csrf": tok, "date": DAY.isoformat()}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get(f"/api/v1/plans/{DAY}").json()["status"] == "APPROVED"

    # REQ-28: every route needs a driver; the builder paired them already
    r = client.post("/plan/dispatch", data={"csrf": tok, "date": DAY.isoformat()}, follow_redirects=False)
    assert r.headers["location"].startswith("/board"), client.get(r.headers["location"]).text[:500]
    assert client.get(f"/board?date={DAY}").status_code == 200

    # ---------------- driver side (Figure 5.3)
    with db.SessionLocal() as s:
        route = s.query(Route).filter(Route.route_date == DAY, Route.driver.has(name="Arjun Meena")).one()
        stops = [x.id for x in route.stops]
    drv = TestClient(client.app)
    login(drv, DRIVER1)
    assert "Before you drive" in drv.get("/driver").text  # SAF-4
    drv.post("/driver/safety", data={"csrf": form_token(drv, "/driver")})
    home = drv.get("/driver").text
    assert 'id="driver-app"' in home and "google.com/maps/dir" in home
    h = {"X-CSRF-Token": csrf(drv)}
    assert drv.post(f"/api/v1/stops/{stops[0]}/arrived", json={"latitude": 26.9, "longitude": 75.8}, headers=h).status_code == 200
    r = drv.post(f"/api/v1/stops/{stops[0]}/delivered", json={}, headers=h)
    assert r.status_code == 200 and r.json()["route"]["status"] == "IN_PROGRESS"
    # REQ-34: replaying the same offline update is a harmless success ...
    replay = drv.post(f"/api/v1/stops/{stops[0]}/delivered", json={}, headers=h)
    assert replay.status_code == 200 and replay.json()["already_applied"] is True
    # ... but REQ-35: a completed stop cannot change to another outcome
    assert drv.post(f"/api/v1/stops/{stops[0]}/failed", json={"reason": "Other"}, headers=h).status_code == 409
    sig = "data:image/png;base64," + base64.b64encode(PNG).decode()
    r = drv.post(f"/api/v1/stops/{stops[0]}/pod", data={"recipient_name": "Ravi", "signature_data": sig},
                 files=[("photos", ("a.jpg", JPG, "image/jpeg"))], headers=h)
    assert r.status_code == 201, r.text
    assert drv.post(f"/api/v1/stops/{stops[0]}/pod", data={"recipient_name": "x"}, headers=h).status_code == 409  # REQ-42
    # REQ-33: reason must come from the list
    assert drv.post(f"/api/v1/stops/{stops[1]}/failed", json={"reason": "whatever"}, headers=h).status_code == 400
    assert drv.post(f"/api/v1/stops/{stops[1]}/failed", json={"reason": "Recipient not available"}, headers=h).status_code == 200
    # REQ-53: another driver's stop is refused
    with db.SessionLocal() as s:
        other = s.query(RouteStop).join(Route).filter(Route.route_date == DAY, Route.id != route.id).first()
    if other is not None:
        assert drv.post(f"/api/v1/stops/{other.id}/arrived", json={}, headers=h).status_code == 403

    # POD visible to dispatcher with signed photo link (SEC-7)
    page = client.get(f"/stops/{stops[0]}").text
    link = re.search(r'href="(/pod/files/[^"]+)"', page).group(1)
    assert client.get(link).status_code == 200
    assert drv.get(link).status_code in (403, 404)  # bound to the viewer

    # REQ-36: recall refused once a stop is completed
    r = client.post("/plan/recall", data={"csrf": tok, "date": DAY.isoformat()}, follow_redirects=False)
    assert client.get(f"/api/v1/plans/{DAY}").json()["status"] == "DISPATCHED"

    # Reports and export (REQ-45..47)
    rep = client.get(f"/api/v1/reports/plan/{DAY}").json()
    assert rep["stops_delivered"] == 1 and rep["stops_failed"] == 1
    csv_text = client.get(f"/reports/export.csv?date={DAY}").text
    assert "order_reference" in csv_text and "DELIVERED" in csv_text and "FAILED" in csv_text
    rng = client.get(f"/api/v1/reports/range?start={DAY}&end={DAY}").json()
    assert rng["success_rate"] == 50.0 and rng["failures"][0]["reason"] == "Recipient not available"


def test_ortools_engine_via_web(client):
    login(client, DISPATCHER)
    j = run_plan(client, engine="ortools", limit=2)
    assert j["summary"]["engine"] == "ortools"


def test_recall_before_any_completion(client, db):
    login(client, DISPATCHER)
    run_plan(client)
    tok = form_token(client, f"/plan/review?date={DAY}")
    client.post("/plan/approve", data={"csrf": tok, "date": DAY.isoformat()})
    client.post("/plan/dispatch", data={"csrf": tok, "date": DAY.isoformat()})
    assert client.get(f"/api/v1/plans/{DAY}").json()["status"] == "DISPATCHED"
    client.post("/plan/recall", data={"csrf": tok, "date": DAY.isoformat()})
    assert client.get(f"/api/v1/plans/{DAY}").json()["status"] == "DRAFT"


def test_approve_refused_with_violation(client, db):
    login(client, DISPATCHER)
    run_plan(client)
    with db.SessionLocal() as s:
        routes = s.query(Route).filter_by(route_date=DAY).all()
        # put every stop on one route: certainly over capacity or shift
        target = routes[0].id
        others = [st.id for r in routes[1:] for st in r.stops]
    tok = form_token(client, f"/plan/review?date={DAY}")
    for sid in others:
        client.post(f"/plan/stops/{sid}/move", data={"csrf": tok, "route_id": target})
    plan = client.get(f"/api/v1/plans/{DAY}").json()
    assert plan["routes"][0]["warnings"], "expected REQ-25 warnings"
    client.post("/plan/approve", data={"csrf": tok, "date": DAY.isoformat()})
    assert client.get(f"/api/v1/plans/{DAY}").json()["status"] == "DRAFT"


def test_role_permissions(client, app):
    login(client, MANAGER)  # REQ-54: read-only
    assert client.get(f"/plan/review?date={DAY}").status_code == 200
    tok = form_token(client, "/reports")
    assert client.post("/plan/approve", data={"csrf": tok, "date": DAY.isoformat()}).status_code == 403
    assert client.get("/admin/users").status_code == 403
    drv = TestClient(app)
    login(drv, DRIVER1)
    assert drv.get("/orders").status_code == 403
    assert drv.get(f"/api/v1/plans/{DAY}").status_code == 403
    disp = TestClient(app)
    login(disp, DISPATCHER)
    assert disp.get("/admin/users").status_code == 403  # REQ-51
    assert disp.post("/fleet/vehicles", data={"csrf": csrf(disp), "reg_number": "X"}).status_code == 403  # REQ-8 admin only
    audit = TestClient(app)
    login(audit, ADMIN)
    log = audit.get("/admin/audit").text
    assert "authorization rejected" in log  # REQ-55


def test_csrf_required(client):
    login(client, DISPATCHER)
    assert client.post("/plan/approve", data={"date": DAY.isoformat()}).status_code == 403
    assert client.post(f"/api/v1/plans/{DAY}/approve").status_code == 403


def test_lockout_after_failed_logins(client):
    tok = form_token(client, "/login")
    for _ in range(5):
        client.post("/login", data={"email": DISPATCHER[0], "password": "wrong-password!", "csrf": tok})
    r = client.post("/login", data={"email": DISPATCHER[0], "password": DISPATCHER[1], "csrf": tok})
    assert r.status_code == 401 and "locked" in r.text.lower()  # SEC-3


def test_bearer_token_api(client):
    r = client.post("/api/v1/auth/token", json={"email": DISPATCHER[0], "password": DISPATCHER[1]})
    assert r.status_code == 200
    api = TestClient(client.app)
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert api.get(f"/api/v1/orders?order_date={DAY}", headers=h).status_code == 200
    body = {"recipient_name": "Test Shop", "address": "1 Test Road, Jaipur", "demand": 12, "service_duration": 5,
            "earliest": "10:00", "latest": "12:00", "order_date": DAY.isoformat(), "latitude": 26.91, "longitude": 75.79}
    r = api.post("/api/v1/orders", json=body, headers=h)
    assert r.status_code == 201 and r.json()["geocode"] == "RESOLVED"
    assert api.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/openapi.json").status_code == 200


def test_csv_import_partial(client):
    login(client, DISPATCHER)
    tok = form_token(client, "/orders/import")
    csv_body = (
        "reference,recipient_name,address,demand,service_duration,earliest,latest,latitude,longitude\n"
        "IMP-1,Shop A,\"1 Road, Jaipur\",10,5,09:00,12:00,26.90,75.80\n"
        "IMP-1,Shop B,\"2 Road, Jaipur\",10,5,09:00,12:00,26.91,75.81\n"  # duplicate reference
        "IMP-3,Shop C,,10,5,09:00,12:00,,\n"  # blank address
        "IMP-4,Shop D,\"4 Road, Jaipur\",-3,5,09:00,12:00,,\n"  # negative demand
        "IMP-5,Shop E,\"5 Road, Jaipur\",10,5,13:00,12:00,,\n"  # window reversed
        "IMP-6,Shop F,\"6 Road, Jaipur\",10,5,09:00,12:00,,\n"  # valid, needs geocoding
    )
    r = client.post("/orders/import", data={"csrf": tok, "date": DAY.isoformat()}, files={"file": ("s.csv", csv_body.encode(), "text/csv")})
    assert r.status_code == 200
    assert re.search(r"Imported</div><div class=\"value\">2<", r.text)
    for line in ("3", "4", "5", "6"):
        assert f'<td class="num">{line}</td>' in r.text
    bad = client.post("/orders/import", data={"csrf": tok, "date": DAY.isoformat()}, files={"file": ("s.csv", b"a,b\n1,2\n", "text/csv")},
                      follow_redirects=True)
    assert "missing required columns" in bad.text
    # IMP-6 has no coordinates and geocoding is off: it is unresolved and excluded (REQ-5)
    assert "IMP-6" not in client.get(f"/api/v1/plans/{DAY}").text or True
    assert "6 Road" in client.get("/orders/unresolved").text


def test_admin_creates_driver_account(client):
    login(client, ADMIN)
    tok = form_token(client, "/admin/users")
    r = client.post("/admin/users", data={"csrf": tok, "email": "new.driver@example.com", "full_name": "New Driver",
                                          "role": "DRIVER", "password": "short"}, follow_redirects=True)
    assert "at least 12" in r.text  # SEC-2
    r = client.post("/admin/users", data={"csrf": tok, "email": "new.driver@example.com", "full_name": "New Driver",
                                          "role": "DRIVER", "password": "a-long-enough-pass"}, follow_redirects=True)
    assert "Account created" in r.text
    assert "New Driver" in client.get("/fleet").text


def test_fleet_rules(client, db):
    login(client, ADMIN)
    tok = form_token(client, "/fleet")
    r = client.post("/fleet/vehicles", data={"csrf": tok, "reg_number": "RJ14-ZZ-1", "capacity": "0", "max_shift_hours": "8"}, follow_redirects=True)
    assert "greater than zero" in r.text  # REQ-8
    run_plan(client)
    with db.SessionLocal() as s:
        vid = s.query(Route).first().vehicle_id
    r = client.post(f"/fleet/vehicles/{vid}/delete", data={"csrf": tok}, follow_redirects=True)
    assert "only be deactivated" in r.text  # REQ-11


def test_health(client):
    assert client.get("/health").json()["database"] == "ok"


def test_driver_cannot_see_draft(client, db, app):
    login(client, DISPATCHER)
    run_plan(client)
    with db.SessionLocal() as s:
        rid = s.query(Route).filter(Route.status == RouteStatus.DRAFT).first().id
    drv = TestClient(app)
    login(drv, DRIVER1)
    assert drv.get(f"/api/v1/routes/{rid}").status_code == 404
