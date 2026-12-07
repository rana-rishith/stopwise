"""Service-layer exceptions.

Each carries the HTTP status the web layer should answer with, so a
business rule failure becomes 400/403/404/409 without extra code.

Keywords and short forms used in this file
------------------------------------------
service : class holding business rules between controllers and repositories
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations


class ServiceError(Exception):
    """A business-rule failure the caller should show to the user."""

    status_code = 400

    def __init__(self, message: str):
        """Keep the user-facing message."""
        super().__init__(message)
        self.message = message


class NotFound(ServiceError):
    status_code = 404


class Forbidden(ServiceError):
    status_code = 403


class Conflict(ServiceError):
    status_code = 409
