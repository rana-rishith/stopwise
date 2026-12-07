"""Append-only audit log (SEC-6) and structured application logging (OTH-11).

Audit events are JSON lines appended to ``data/audit.log``. The file is
only ever opened in append mode by the application.

Keywords and short forms used in this file
------------------------------------------
audit log                             : append-only record of security and plan events (SEC-6)
JSON                                  : JavaScript Object Notation - the API's data format
UTC                                   : Coordinated Universal Time; all timestamps are stored in UTC
SEC-n / PER-n / QUA-n / SAF-n / OTH-n : security, performance, quality, safety and other non-
                                        functional requirements
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import json
import logging
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.Lock()
_path: Path | None = None

AUDITED = {
    "sign_in",
    "sign_in_failed",
    "account_locked",
    "sign_out",
    "plan_optimised",
    "plan_approved",
    "plan_dispatched",
    "plan_recalled",
    "artefact_deleted",
    "account_created",
    "account_changed",
    "password_changed",
    "authorization_rejected",
    "pod_purged",
}


def configure(path: Path) -> None:
    """Point the audit log at a file and make sure its folder exists."""
    global _path
    _path = path
    path.parent.mkdir(parents=True, exist_ok=True)


def record(event: str, user: str | None = None, **detail) -> None:
    """Append one audit event (JSON line) to the log file and to the structured application log."""
    entry = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, "user": user, **detail}
    logging.getLogger("route_optimizer.audit").info(event, extra={"audit": entry})
    if _path is None:
        return
    line = json.dumps(entry, default=str)
    with _lock, open(_path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def read_recent(limit: int = 200) -> list[dict]:
    """Return the newest audit events first, for the admin audit page."""
    if _path is None or not _path.is_file():
        return []
    with open(_path, encoding="utf-8") as fh:
        lines = fh.readlines()[-limit:]
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        """Format a log record as one JSON object per line (structured logging, OTH-11)."""
        data = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if hasattr(record, "audit"):
            data["audit"] = record.audit
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str)


def setup_logging(level: str = "INFO") -> None:
    """Install the JSON log handler on the root logger once."""
    root = logging.getLogger()
    if any(getattr(h, "_ro", False) for h in root.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler._ro = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(level)
