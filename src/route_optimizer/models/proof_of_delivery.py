"""ERD entity PROOF_OF_DELIVERY (Class Diagram 1).

Relationships name other entities as strings or type hints only; SQLAlchemy
resolves them once every entity module is imported (see models/__init__.py).
(Short forms: GLOSSARY.md at the repository root and models/base.py.)
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from route_optimizer.models.base import Base, utcnow

if TYPE_CHECKING:  # type hints only; avoids circular imports
    from route_optimizer.models.route_stop import RouteStop
    from route_optimizer.models.user import User


class ProofOfDelivery(Base):
    __tablename__ = "proof_of_delivery"
    id: Mapped[int] = mapped_column("pod_id", primary_key=True)
    route_stop_id: Mapped[int] = mapped_column(ForeignKey("route_stop.route_stop_id", ondelete="CASCADE"), unique=True)
    photo_url: Mapped[str] = mapped_column(Text, default="[]")  # JSON list, up to 3 (REQ-39)
    gps_latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    gps_longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    signature_data: Mapped[str] = mapped_column(Text, default="")  # PNG data URL (REQ-38)
    recipient_name: Mapped[str] = mapped_column(String(100), default="")  # REQ-38
    captured_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("user.user_id"), nullable=True)  # REQ-40

    route_stop: Mapped[RouteStop] = relationship(back_populates="pod")
    captured_by: Mapped[User | None] = relationship()

    @property
    def photos(self) -> list[str]:
        """Photo file names, stored as a JSON list in photo_url."""
        try:
            return list(json.loads(self.photo_url or "[]"))
        except ValueError:
            return []

    @photos.setter
    def photos(self, value: list[str]) -> None:
        """Photo file names, stored as a JSON list in photo_url."""
        self.photo_url = json.dumps(list(value))

    def capture(self, recipient_name: str, signature_data: str, lat: float | None, lng: float | None, by: User) -> None:
        """Fill the POD fields from what the driver captured (REQ-38, REQ-40)."""
        self.recipient_name = recipient_name
        self.signature_data = signature_data
        self.gps_latitude, self.gps_longitude = lat, lng
        self.captured_by_user_id = by.id
        self.captured_at = utcnow()

    def validate_gps(self) -> bool:
        """True when no position was given or it is a valid latitude/longitude."""
        lat, lng = self.gps_latitude, self.gps_longitude
        if lat is None or lng is None:
            return True  # position is optional ("where available", REQ-40)
        return -90 <= lat <= 90 and -180 <= lng <= 180
