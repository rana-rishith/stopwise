"""ASGI entry point: ``uvicorn route_optimizer.main:app``.

Tables are managed by Alembic migrations (``route-optimizer init-db``), so
the app does not create them itself here.
"""

from route_optimizer.web.app import create_app

app = create_app(create_tables=False)
