"""Background optimisation runs with progress and cancel (REQ-18, REQ-21).

The solver can take up to the full time budget, so it runs on a worker
thread with its own database session. The browser polls the job for
progress and can cancel it; a cancelled run leaves the previous draft as
it was.

Keywords and short forms used in this file
------------------------------------------
OR-Tools : Google's open-source operations-research library; its routing solver is one engine
API      : application programming interface; here the versioned REST interface under /api/v1
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date

from route_optimizer.optimizer import CancelToken
from route_optimizer.services.errors import ServiceError

log = logging.getLogger(__name__)


@dataclass
class SolverJob:
    id: str
    day: date
    engine: str
    time_limit_s: int
    user_id: int
    state: str = "running"  # running | done | failed | cancelled
    phase: str = "starting"
    started: float = field(default_factory=time.monotonic)
    best_distance_km: float | None = None
    message: str = ""
    summary: dict | None = None
    cancel: CancelToken = field(default_factory=CancelToken, repr=False)

    def public(self) -> dict:
        """JSON-safe view of the job for the progress page."""
        return {
            "id": self.id,
            "day": self.day.isoformat(),
            "engine": self.engine,
            "time_limit_s": self.time_limit_s,
            "state": self.state,
            "phase": self.phase,
            "elapsed_s": round(time.monotonic() - self.started, 1),
            "best_distance_km": self.best_distance_km,
            "message": self.message,
            "summary": self.summary,
        }


class SolverJobManager:
    def __init__(self, db, settings):
        """Database + settings for worker sessions; jobs kept in memory."""
        self.db = db
        self.settings = settings
        self.jobs: dict[str, SolverJob] = {}
        self._lock = threading.Lock()

    def start(self, day: date, engine: str, time_limit_s: int, vehicle_ids, driver_pairs, user) -> SolverJob:
        """Start one job per date on a background thread."""
        with self._lock:
            for j in self.jobs.values():
                if j.day == day and j.state == "running":
                    raise ServiceError("An optimisation for this date is already running.")
            job = SolverJob(id=uuid.uuid4().hex[:12], day=day, engine=engine, time_limit_s=time_limit_s, user_id=user.id)
            self.jobs[job.id] = job
        t = threading.Thread(target=self._run, args=(job, vehicle_ids, driver_pairs), daemon=True)
        t.start()
        return job

    def assert_idle(self, day: date) -> None:
        """Refuse plan changes for a date while its optimisation is running."""
        if any(j.day == day and j.state == "running" for j in self.jobs.values()):
            raise ServiceError("An optimisation for this date is still running. Wait for it to finish or cancel it.")

    def get(self, job_id: str) -> SolverJob | None:
        """Job by id."""
        return self.jobs.get(job_id)

    def cancel(self, job_id: str) -> SolverJob | None:
        """Signal a running job to stop."""
        job = self.jobs.get(job_id)
        if job is not None and job.state == "running":
            job.cancel.cancel()
            job.phase = "cancelling"
        return job

    def _run(self, job: SolverJob, vehicle_ids, driver_pairs) -> None:
        """Worker thread body: own DB session, run plan_day, record the outcome."""
        from route_optimizer.models import User
        from route_optimizer.services.route_planning_service import RoutePlanningService

        session = self.db.SessionLocal()
        try:
            user = session.get(User, job.user_id)

            def progress(phase: str, info: dict) -> None:
                job.phase = {"matrix": "building travel matrix", "construct": "constructing routes", "improve": "improving routes"}.get(
                    phase, phase
                )
                dist = info.get("distance")
                if dist is not None:
                    job.best_distance_km = round(dist / 1000, 2)

            summary = RoutePlanningService(session, self.settings).plan_day(
                job.day,
                engine=job.engine,
                time_limit_s=job.time_limit_s,
                vehicle_ids=vehicle_ids,
                driver_for_vehicle=driver_pairs,
                user=user,
                cancel=job.cancel,
                on_progress=progress,
            )
            if summary is None:
                job.state, job.phase, job.message = "cancelled", "cancelled", "Optimisation cancelled. The previous draft is unchanged."
            else:
                job.summary = asdict(summary)
                job.summary["day"] = summary.day.isoformat()
                job.state, job.phase = "done", "done"
        except ServiceError as exc:
            session.rollback()
            job.state, job.phase, job.message = "failed", "failed", exc.message
        except Exception as exc:  # pragma: no cover - surfaced to the user
            session.rollback()
            log.exception("optimisation job failed")
            job.state, job.phase, job.message = "failed", "failed", f"Unexpected error: {exc}"
        finally:
            session.close()
