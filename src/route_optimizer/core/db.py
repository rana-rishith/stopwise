"""Database engine and session factory (SQLAlchemy 2.x).

Keywords and short forms used in this file
------------------------------------------
ORM          : object-relational mapper (SQLAlchemy) - Python classes mapped to tables
session (DB) : SQLAlchemy unit of work; changes are written on commit
PK / FK      : primary key / foreign key
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> Engine:
    """Create the SQLAlchemy engine; for SQLite, allow use from worker threads and enforce foreign keys."""
    kwargs = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _):  # enforce foreign keys in SQLite
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    return engine


class Database:
    def __init__(self, url: str):
        """Hold the engine and a session factory (SessionLocal)."""
        self.engine = make_engine(url)
        self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)

    def create_all(self) -> None:
        """Create any missing tables directly from the models (used by tests)."""
        from route_optimizer import models  # noqa: F401  (register tables)

        Base.metadata.create_all(self.engine)

    def drop_all(self) -> None:
        """Drop every table (tests only)."""
        from route_optimizer import models  # noqa: F401

        Base.metadata.drop_all(self.engine)

    def session(self) -> Iterator[Session]:
        """Yield a session and always close it."""
        db = self.SessionLocal()
        try:
            yield db
        finally:
            db.close()
