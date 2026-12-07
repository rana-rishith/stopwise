"""Application settings, read from environment variables or a ``.env`` file
(SRS OTH-10). Every variable is optional; see ``.env.example``.

Keywords and short forms used in this file
------------------------------------------
OSRM            : Open Source Routing Machine - free road-network routing server (Table service
                  gives travel matrices)
haversine       : great-circle (straight-line over the Earth) distance between two coordinates
circuity factor : multiplier turning straight-line distance into an estimate of road distance
                  (default 1.3)
Nominatim       : OpenStreetMap's free geocoder (address -> coordinates), max 1 request/second
ORS             : OpenRouteService - hosted routing + geocoding API; free plan needs an API key
API key         : secret that identifies your account to a web service; kept in .env (gitignored)
place_rank      : Nominatim precision: 30 = building, 26 = street, 16 = city; confidence = rank/30
POD             : proof of delivery - recipient name, signature, photos, GPS position
UTC             : Coordinated Universal Time; all timestamps are stored in UTC
IST             : India Standard Time (UTC+05:30), the default display zone (Asia/Kolkata)
BR-n            : business rule in the SRS
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

# src/route_optimizer/core/config.py -> repository root is three folders up
PROJECT_ROOT = Path(__file__).resolve().parents[3]

# TBD-2 resolved: the configured list of delivery failure reasons (REQ-33).
DEFAULT_FAILURE_REASONS = (
    "Recipient not available",
    "Address not found",
    "Refused by recipient",
    "Premises closed",
    "Access restricted",
    "Goods damaged",
    "Vehicle problem",
    "Other",
)


def _load_dotenv(path: Path) -> None:
    """Read KEY=VALUE lines from .env into the environment without overriding real variables."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _env(name: str, default: str) -> str:
    """Read one environment variable with a default."""
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str = field(repr=False)  # may contain the database password
    secret_key: str = field(repr=False)
    timezone: str = "Asia/Kolkata"  # BR-10
    # optimisation
    routing_provider: str = "osrm"  # REQ-17: "osrm", "ors" or "haversine"
    osrm_url: str = "https://router.project-osrm.org"
    ors_api_key: str = field(default="", repr=False)  # secret: repr=False keeps it out of logs and tracebacks
    circuity_factor: float = 1.3
    average_speed_kmh: float = 30.0
    default_time_limit_s: int = 60  # REQ-18
    min_time_limit_s: int = 5
    max_time_limit_s: int = 300
    # geocoding (REQ-4)
    geocoder: str = "nominatim"  # "nominatim", "ors" or "none"
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    geocode_min_confidence: float = 0.6  # TBD-3 resolved
    contact_email: str = ""
    # security (SEC-2..4)
    password_min_length: int = 12
    lockout_attempts: int = 5
    lockout_minutes: int = 15
    session_max_age_h: int = 12
    session_idle_min: int = 60
    secure_cookies: bool = False
    # operations
    failure_reasons: tuple[str, ...] = field(default=DEFAULT_FAILURE_REASONS)
    pod_retention_days: int = 365  # BR-8 / TBD-5
    max_import_rows: int = 1000
    max_photo_bytes: int = 1024 * 1024  # REQ-39

    @property
    def upload_dir(self) -> Path:
        """Folder for proof-of-delivery photos."""
        return self.data_dir / "pod"

    @property
    def cache_dir(self) -> Path:
        """Folder for cached distance matrices (REQ-17)."""
        return self.data_dir / "cache"

    @property
    def audit_log(self) -> Path:
        """Path of the append-only audit log (SEC-6)."""
        return self.data_dir / "audit.log"


def get_settings(**overrides) -> Settings:
    """Build Settings from environment variables/.env; keyword overrides are used by tests."""
    _load_dotenv(PROJECT_ROOT / ".env")
    data_dir = Path(overrides.pop("data_dir", None) or _env("RO_DATA_DIR", str(PROJECT_ROOT / "data")))
    data_dir.mkdir(parents=True, exist_ok=True)
    secret = _env("RO_SECRET_KEY", "")
    if not secret:
        key_file = data_dir / ".secret_key"
        if key_file.is_file():
            secret = key_file.read_text(encoding="utf-8").strip()
        else:
            secret = secrets.token_urlsafe(48)
            key_file.write_text(secret, encoding="utf-8")
    reasons = _env("RO_FAILURE_REASONS", "")
    values = dict(
        data_dir=data_dir,
        database_url=_env("RO_DATABASE_URL", "sqlite:///" + (data_dir / "route_optimizer.db").as_posix()),
        secret_key=secret,
        timezone=_env("RO_TIMEZONE", "Asia/Kolkata"),
        routing_provider=_env("RO_ROUTING_PROVIDER", "osrm"),
        osrm_url=_env("RO_OSRM_URL", "https://router.project-osrm.org"),
        ors_api_key=_env("RO_ORS_API_KEY", "").strip(),
        circuity_factor=float(_env("RO_CIRCUITY_FACTOR", "1.3")),
        average_speed_kmh=float(_env("RO_AVERAGE_SPEED_KMH", "30")),
        default_time_limit_s=int(_env("RO_TIME_LIMIT_S", "60")),
        geocoder=_env("RO_GEOCODER", "nominatim"),
        nominatim_url=_env("RO_NOMINATIM_URL", "https://nominatim.openstreetmap.org"),
        geocode_min_confidence=float(_env("RO_GEOCODE_MIN_CONFIDENCE", "0.6")),
        contact_email=_env("RO_CONTACT_EMAIL", ""),
        secure_cookies=_env("RO_SECURE_COOKIES", "0") == "1",
        pod_retention_days=int(_env("RO_POD_RETENTION_DAYS", "365")),
        failure_reasons=tuple(r.strip() for r in reasons.split(";") if r.strip()) or DEFAULT_FAILURE_REASONS,
    )
    values.update(overrides)
    return Settings(**values)
