from __future__ import annotations

import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from route_optimizer.cli.seed import seed_demo
from route_optimizer.core import audit
from route_optimizer.core.config import get_settings
from route_optimizer.core.db import Database
from route_optimizer.web.app import create_app

DAY = date(2026, 10, 12)
ADMIN = ("admin@routeoptimizer.local", "Admin@Route2026")
DISPATCHER = ("dispatcher@routeoptimizer.local", "Dispatch@Route2026")
MANAGER = ("manager@routeoptimizer.local", "Manager@Route2026")
DRIVER1 = ("driver1@routeoptimizer.local", "Driver@Route2026")


@pytest.fixture()
def settings(tmp_path):
    return get_settings(
        data_dir=tmp_path,
        routing_provider="haversine",
        geocoder="none",
        default_time_limit_s=5,
        min_time_limit_s=1,
    )


@pytest.fixture()
def db(settings):
    audit.configure(settings.audit_log)
    database = Database(settings.database_url)
    database.create_all()
    with database.SessionLocal() as s:
        seed_demo(s, DAY, fast_hash=True)
    return database


@pytest.fixture()
def session(db):
    with db.SessionLocal() as s:
        yield s


@pytest.fixture()
def app(settings, db):
    return create_app(settings)


def login(client: TestClient, who) -> TestClient:
    page = client.get("/login")
    token = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    r = client.post("/login", data={"email": who[0], "password": who[1], "csrf": token}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return client


def csrf(client: TestClient) -> str:
    return client.get("/api/v1/me").json()["csrf"]


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c
