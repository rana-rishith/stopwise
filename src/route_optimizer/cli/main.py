"""Command line: ``python -m route_optimizer <command>`` (or ``route-optimizer``).

  init-db [--seed] [--date YYYY-MM-DD]   create or upgrade the database
  create-admin --email E                  add an administrator (password is asked, never an argument)
  serve [--host H] [--port P] [--reload] run the web application
  geocode                                 locate pending addresses now
  purge-pod                               delete POD older than the retention period (BR-8)
  bench [--n N] [--seeds K] [--time T] [--solomon FILE]
                                          compare the two engines (QUA-6)

Keywords and short forms used in this file
------------------------------------------
CLI       : command-line interface (python -m route_optimizer ...)
Alembic   : database migration tool for SQLAlchemy (OTH-1)
migration : versioned script that changes the database schema
ASGI      : Asynchronous Server Gateway Interface - how uvicorn runs FastAPI
POD       : proof of delivery - recipient name, signature, photos, GPS position
Solomon   : standard VRPTW benchmark instances (C101, R101, ...) from Solomon (1987)
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import argparse
import sys
from datetime import date


def _migrate(settings) -> None:
    """Run Alembic migrations up to the newest revision ('head') against the configured database.

    The migration scripts ship inside the package (route_optimizer/migrations),
    so this works the same from a source checkout, an installed wheel or Docker."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parent.parent / "migrations"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    command.upgrade(cfg, "head")


def cmd_init_db(args) -> None:
    """CLI 'init-db': create or upgrade the schema, then optionally load the demo data set."""
    from route_optimizer.cli.seed import DEMO_ACCOUNTS, DRIVER_PASSWORD, seed_demo
    from route_optimizer.core.config import get_settings
    from route_optimizer.core.db import Database

    settings = get_settings()
    _migrate(settings)
    from sqlalchemy.engine import make_url

    # hide_password: the URL may hold the database password; never print it.
    print(f"Database ready: {make_url(settings.database_url).render_as_string(hide_password=True)}")
    if args.seed:
        db = Database(settings.database_url)
        with db.SessionLocal() as s:
            # 'Today' in the display time zone, not the machine's (a Docker container runs on UTC).
            from route_optimizer.core.timeutil import today

            info = seed_demo(s, date.fromisoformat(args.date) if args.date else today(settings.timezone))
        if info.get("skipped"):
            print("Demo data not added: the database already has users.")
        else:
            print(f"Demo data added: {info['orders']} orders for {info['day']} and the day after.")
            print("Sign in with:")
            for email, pw, role, _ in DEMO_ACCOUNTS:
                print(f"  {role.value:<20} {email:<36} {pw}")
            print(f"  {'DRIVER':<20} driver1..4@routeoptimizer.local     {DRIVER_PASSWORD}")


def cmd_create_admin(args) -> None:
    """CLI 'create-admin': add an administrator without the public demo accounts (first server install)."""
    from getpass import getpass

    from route_optimizer.core import audit
    from route_optimizer.core.config import get_settings
    from route_optimizer.core.db import Database
    from route_optimizer.services import AuthService, ServiceError

    settings = get_settings()
    _migrate(settings)
    audit.configure(settings.audit_log)
    password = getpass("New password: ")
    if getpass("Repeat the password: ") != password:
        raise SystemExit("The passwords are not the same. No account was created.")
    db = Database(settings.database_url)
    with db.SessionLocal() as s:
        try:
            user = AuthService(s, settings).create_admin(args.email, password)
        except ServiceError as e:
            raise SystemExit(f"{e} No account was created.") from None
    print(f"Administrator created: {user.email}")


def cmd_serve(args) -> None:
    """CLI 'serve': migrate, then start the ASGI (Asynchronous Server Gateway Interface) server uvicorn."""
    import uvicorn

    from route_optimizer.core.config import get_settings

    _migrate(get_settings())
    uvicorn.run("route_optimizer.main:app", host=args.host, port=args.port, reload=args.reload, log_config=None)


def cmd_geocode(args) -> None:
    """CLI 'geocode': resolve every customer address still waiting for coordinates."""
    from route_optimizer.core.config import get_settings
    from route_optimizer.core.db import Database
    from route_optimizer.services import OrderService, make_geocoder

    settings = get_settings()
    db = Database(settings.database_url)
    with db.SessionLocal() as s:
        n = OrderService(s, settings).geocode_pending(make_geocoder(settings))
    print(f"Resolved {n} address(es).")


def cmd_purge(args) -> None:
    """CLI 'purge-pod': delete proof-of-delivery (POD) records older than the retention period (BR-8)."""
    from route_optimizer.core.config import get_settings
    from route_optimizer.core.db import Database
    from route_optimizer.core.timeutil import today
    from route_optimizer.services import PodService

    settings = get_settings()
    db = Database(settings.database_url)
    with db.SessionLocal() as s:
        n = PodService(s, settings).purge_expired(today(settings.timezone))
    print(f"Deleted {n} proof-of-delivery record(s) older than {settings.pod_retention_days} days.")


def cmd_bench(args) -> None:
    """CLI 'bench': compare the native and OR-Tools engines on the same instances (QUA-6)."""
    from route_optimizer.cli.bench import run

    run(n=args.n, seeds=args.seeds, time_limit=args.time, solomon=args.solomon, vehicles=args.vehicles)


def main(argv: list[str] | None = None) -> None:
    """Parse the command line (argparse) and dispatch to the chosen sub-command."""
    p = argparse.ArgumentParser(prog="route-optimizer", description="Route Optimizer - delivery route planning and dispatch")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("init-db", help="create or upgrade the database")
    a.add_argument("--seed", action="store_true", help="add demo data (Jaipur depot, fleet, users, orders)")
    a.add_argument("--date", help="first demo delivery date (default today)")
    a.set_defaults(fn=cmd_init_db)
    a = sub.add_parser("create-admin", help="add an administrator (asks for the password)")
    a.add_argument("--email", required=True)
    a.set_defaults(fn=cmd_create_admin)
    a = sub.add_parser("serve", help="run the web application")
    a.add_argument("--host", default="127.0.0.1")
    a.add_argument("--port", type=int, default=8000)
    a.add_argument("--reload", action="store_true")
    a.set_defaults(fn=cmd_serve)
    sub.add_parser("geocode", help="locate pending addresses").set_defaults(fn=cmd_geocode)
    sub.add_parser("purge-pod", help="apply the POD retention period (BR-8)").set_defaults(fn=cmd_purge)
    a = sub.add_parser("bench", help="compare the two engines")
    a.add_argument("--n", type=int, default=50, help="orders per random instance")
    a.add_argument("--vehicles", type=int, default=5)
    a.add_argument("--seeds", type=int, default=3)
    a.add_argument("--time", type=int, default=10, help="time budget per run (s)")
    a.add_argument("--solomon", help="path to a Solomon VRPTW file, e.g. C101.txt")
    a.set_defaults(fn=cmd_bench)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
