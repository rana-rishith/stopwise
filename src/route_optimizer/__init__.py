"""Route Optimizer - Delivery Route Planning and Dispatch System (CVRPTW).

Package layout (outer layers depend on inner ones, never the reverse):

    web/           HTML pages: FastAPI app, controllers, Jinja templates, CSS/JS   (presentation)
    api/           REST API v1 (JSON), OpenAPI at /api/docs                        (presentation)
    services/      business rules: auth, orders, planning, dispatch, POD, fleet    (application)
    optimizer/     CVRPTW solver, DFD process 2.0 (2.1 matrix ... 2.4 feasibility)  (domain logic)
    repositories/  Repository[T] + one repository per entity                      (persistence)
    models/        the nine ERD entities, one module each                          (domain model)
    integrations/  outside services: geocoding, road routing, Google Maps links   (adapters)
    core/          settings, database, password hashing, audit log, time helpers  (cross-cutting)
    cli/           command line: init-db, serve, geocode, purge-pod, bench, demo seed
    migrations/    Alembic schema migrations

Short forms: CVRPTW = capacitated vehicle routing problem with time windows;
DFD = data flow diagram; ERD = entity-relationship diagram; POD = proof of
delivery. Full list: GLOSSARY.md.
"""

__version__ = "1.1.0"
