"""ERD entity USER (Class Diagram 1).

Relationships name other entities as strings or type hints only; SQLAlchemy
resolves them once every entity module is imported (see models/__init__.py).
(Short forms: GLOSSARY.md at the repository root and models/base.py.)
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from route_optimizer.models.base import Base, _enum, utcnow
from route_optimizer.models.enums import RecordStatus, RoleType

if TYPE_CHECKING:  # type hints only; avoids circular imports
    from route_optimizer.models.driver import Driver


# ---------------------------------------------------------------- entities
class User(Base):
    __tablename__ = "user"
    id: Mapped[int] = mapped_column("user_id", primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)  # REQ-49
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[RoleType] = mapped_column(_enum(RoleType))
    status: Mapped[RecordStatus] = mapped_column(_enum(RecordStatus), default=RecordStatus.ACTIVE)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)  # SEC-3
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # SEC-3
    password_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)  # SEC-4
    session_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # SEC-4: bumped on sign-out

    driver: Mapped[Driver | None] = relationship(back_populates="user", uselist=False)

    def authenticate(self, pwd: str) -> bool:
        """True when the account is active and the password matches (Class Diagram 1)."""
        from route_optimizer.core.security import verify_password

        return self.status == RecordStatus.ACTIVE and verify_password(pwd, self.password_hash)

    def has_role(self, *roles: RoleType) -> bool:
        """True when the user has any of the given roles."""
        return self.role in roles
