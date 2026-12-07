"""PodService (Class Diagram 3) - SRS 4.6 Proof of Delivery Capture.

REQ-37 prompted after "delivered", may be skipped
REQ-38 recipient name (<= 100 chars) and a signature image
REQ-39 up to three photos, JPEG or PNG, 1 MB or less each
REQ-40 capturing user, time and device position
REQ-42 read-only once stored; only an administrator may delete, logged
SEC-7  files served only through authenticated, time-limited URLs
BR-8   deleted automatically after the retention period

Keywords and short forms used in this file
------------------------------------------
POD          : proof of delivery - recipient name, signature, photos, GPS position
GPS          : Global Positioning System - here, the phone's latitude/longitude
bearer token : signed token sent as 'Authorization: Bearer <token>' by API clients
BR-n         : business rule in the SRS
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import base64
import shutil
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from route_optimizer.core import audit
from route_optimizer.core.config import Settings
from route_optimizer.core.security import TokenSigner
from route_optimizer.models import ProofOfDelivery, RoleType, RouteStop, StopStatus, User, utcnow
from route_optimizer.repositories import DriverRepository, PodRepository, RouteStopRepository
from route_optimizer.services.errors import Conflict, Forbidden, NotFound, ServiceError

MAGIC = {b"\xff\xd8\xff": ".jpg", b"\x89PNG\r\n\x1a\n": ".png"}
MAX_PHOTOS = 3
MAX_SIGNATURE_BYTES = 300 * 1024
FILE_URL_TTL_S = 15 * 60


def sniff(data: bytes) -> str | None:
    """File type from its first bytes ('magic numbers'): .jpg, .png or None."""
    for magic, ext in MAGIC.items():
        if data.startswith(magic):
            return ext
    return None


class PodService:
    def __init__(self, session: Session, settings: Settings):
        """Bind repositories and the token signer."""
        self.s = session
        self.settings = settings
        self.pods = PodRepository(session)
        self.stops = RouteStopRepository(session)
        self.drivers = DriverRepository(session)
        self.signer = TokenSigner(settings.secret_key)

    def _stop(self, stop_id: int, user: User, write: bool) -> RouteStop:
        """Load a stop the user may read/write POD for."""
        stop = self.stops.find_full(stop_id)
        if stop is None:
            raise NotFound("Stop not found.")
        if user.role == RoleType.DRIVER:
            driver = self.drivers.find_by_user(user.id)
            if driver is None or stop.route.driver_id != driver.id:
                audit.record("authorization_rejected", user.email, action="pod", stop=stop_id)
                raise Forbidden("This stop is not on your route.")
        elif write and user.role != RoleType.ADMINISTRATOR:
            audit.record("authorization_rejected", user.email, action="pod.store", stop=stop_id)
            raise Forbidden("Only the assigned driver or an administrator can record proof of delivery.")
        return stop

    def store(
        self,
        stop_id: int,
        user: User,
        recipient_name: str,
        signature_data: str = "",
        photos: list[bytes] | None = None,
        lat: float | None = None,
        lng: float | None = None,
        captured_at: datetime | None = None,
    ) -> ProofOfDelivery:
        """Validate and store POD once per stop; files go under data/pod/<stop>/."""
        stop = self._stop(stop_id, user, write=True)
        if stop.status != StopStatus.DELIVERED:
            raise Conflict("Proof of delivery is recorded after the stop is marked delivered.")
        if captured_at is not None:
            from datetime import timedelta

            now = utcnow()
            if captured_at.tzinfo is None or not (now - timedelta(days=2) <= captured_at <= now + timedelta(minutes=5)):
                raise ServiceError("captured_at must include a time zone and be within the last two days.")
        if stop.pod is not None:
            existing = stop.pod.captured_at
            if captured_at is not None and existing is not None and stop.pod.captured_by_user_id == user.id:
                ex = existing if existing.tzinfo else existing.replace(tzinfo=captured_at.tzinfo)
                if abs((ex - captured_at).total_seconds()) < 1:
                    return stop.pod  # REQ-41: the same queued upload replayed - already stored
            raise Conflict("Proof of delivery for this stop is already stored and is read-only (REQ-42).")
        name = (recipient_name or "").strip()
        if len(name) > 100:
            raise ServiceError("Recipient name must be 100 characters or fewer.")
        sig = (signature_data or "").strip()
        if sig:
            if not sig.startswith("data:image/png;base64,"):
                raise ServiceError("The signature must be a PNG image.")
            try:
                raw = base64.b64decode(sig.split(",", 1)[1], validate=True)
            except ValueError:
                raise ServiceError("The signature image is corrupt.")
            if len(raw) > MAX_SIGNATURE_BYTES or sniff(raw) != ".png":
                raise ServiceError("The signature must be a PNG image under 300 KB.")
        photos = [p for p in (photos or []) if p]
        if len(photos) > MAX_PHOTOS:
            raise ServiceError("Attach at most three photographs.")
        for p in photos:
            if len(p) > self.settings.max_photo_bytes:
                raise ServiceError("Each photograph must be 1 MB or smaller.")
            if sniff(p) is None:
                raise ServiceError("Photographs must be JPEG or PNG images.")
        if not name and not sig and not photos:
            raise ServiceError("Enter the recipient name, a signature or a photograph, or skip this step.")

        pod = ProofOfDelivery(route_stop_id=stop.id)
        pod.capture(name, sig, lat, lng, user)
        if captured_at is not None:
            pod.captured_at = captured_at
        if not pod.validate_gps():
            pod.gps_latitude = pod.gps_longitude = None
        folder = self.settings.upload_dir / str(stop.id)
        folder.mkdir(parents=True, exist_ok=True)
        names = []
        for p in photos:
            fname = f"{uuid.uuid4().hex}{sniff(p)}"
            (folder / fname).write_bytes(p)
            names.append(fname)
        pod.photos = names
        self.pods.save(pod)
        self.s.commit()
        return pod

    def verify_gps(self, pod: ProofOfDelivery) -> bool:
        """Class Diagram 3 name for POD position validation."""
        return pod.validate_gps()

    def view(self, stop_id: int, user: User) -> ProofOfDelivery | None:
        """POD of a stop the user may see."""
        self._stop(stop_id, user, write=False)
        return self.pods.find_by_stop(stop_id)

    # --- SEC-7 time-limited file URLs ---------------------------------------
    def file_token(self, pod: ProofOfDelivery, name: str, user: User) -> str:
        """Signed, user-bound token for one photo (expires in 15 min, SEC-7)."""
        return self.signer.dumps({"s": pod.route_stop_id, "f": name, "u": user.id}, salt="pod-file")

    def resolve_file(self, token: str, user: User) -> Path:
        """Check a photo token and return the file path."""
        data = self.signer.loads(token, salt="pod-file", max_age_s=FILE_URL_TTL_S)
        if not data or data.get("u") != user.id:
            raise Forbidden("This link has expired. Reopen the stop to get a new one.")
        pod = self.view(int(data["s"]), user)
        if pod is None or data["f"] not in pod.photos:
            raise NotFound("File not found.")
        path = self.settings.upload_dir / str(data["s"]) / data["f"]
        if not path.is_file():
            raise NotFound("File not found.")
        return path

    # --- REQ-42 / BR-8 --------------------------------------------------
    def delete(self, stop_id: int, user: User, reason: str) -> None:
        """Administrator-only deletion with a reason, audited (REQ-42)."""
        if user.role != RoleType.ADMINISTRATOR:
            audit.record("authorization_rejected", user.email, action="pod.delete", stop=stop_id)
            raise Forbidden("Only an administrator can delete proof of delivery.")
        if not (reason or "").strip():
            raise ServiceError("Give a reason for deleting this record.")
        pod = self.pods.find_by_stop(stop_id)
        if pod is None:
            raise NotFound("No proof of delivery for this stop.")
        self._remove(pod)
        self.s.commit()
        audit.record("artefact_deleted", user.email, stop=stop_id, reason=reason.strip()[:200])

    def _remove(self, pod: ProofOfDelivery) -> None:
        """Delete the record and its photo folder."""
        shutil.rmtree(self.settings.upload_dir / str(pod.route_stop_id), ignore_errors=True)
        self.s.delete(pod)

    def purge_expired(self, today: date) -> int:
        """Delete POD older than the retention period (BR-8)."""
        cutoff = today - timedelta(days=self.settings.pod_retention_days)
        old = self.pods.find_older_than(cutoff)
        for pod in old:
            self._remove(pod)
        self.s.commit()
        if old:
            audit.record("pod_purged", None, count=len(old), before=cutoff.isoformat())
        return len(old)


def now() -> datetime:
    """Current UTC time (kept for callers that import it from here)."""
    return utcnow()
