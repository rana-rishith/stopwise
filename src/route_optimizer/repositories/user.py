"""UserRepository: queries for one ERD entity (Class Diagram 3). Short forms: see base.py."""

from __future__ import annotations

from sqlalchemy import func, select

from route_optimizer.models import (
    User,
)
from route_optimizer.repositories.base import Repository


class UserRepository(Repository[User]):
    model = User

    def find_by_username(self, u: str) -> User | None:
        """Account by username, case-insensitive."""
        return self.s.scalars(select(User).where(func.lower(User.username) == u.lower())).first()

    def find_by_email(self, email: str) -> User | None:
        """Account by email, case-insensitive (sign-in uses email, REQ-49)."""
        return self.s.scalars(select(User).where(func.lower(User.email) == email.strip().lower())).first()
