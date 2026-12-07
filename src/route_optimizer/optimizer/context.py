"""SearchContext - what every strategy needs while it runs.

Keywords and short forms used in this file
------------------------------------------
matrix   : DistanceMatrix: pairwise distances (m) and travel times (s) between all nodes
feasible : satisfies every constraint: capacity, time windows, depot hours, shift, locks
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from route_optimizer.optimizer.feasibility import FeasibilityChecker
from route_optimizer.optimizer.matrix import DistanceMatrix


class CancelToken:
    """Thread-safe flag a caller sets to stop a running optimisation (REQ-21)."""

    def __init__(self) -> None:
        """Wrap a threading.Event so other threads can signal 'stop'."""
        import threading

        self._event = threading.Event()

    def cancel(self) -> None:
        """Ask the running optimisation to stop."""
        self._event.set()

    @property
    def cancelled(self) -> bool:
        """True once cancel() was called."""
        return self._event.is_set()


@dataclass
class SearchContext:
    matrix: DistanceMatrix
    checker: FeasibilityChecker
    deadline: float  # time.monotonic() value
    cancel: CancelToken = field(default_factory=CancelToken)
    on_progress: Callable[[str, dict], None] | None = None
    seed: int = 42

    def should_stop(self) -> bool:
        """True when cancelled or the time budget has run out."""
        return self.cancel.cancelled or time.monotonic() >= self.deadline

    def remaining(self) -> float:
        """Seconds left in the time budget."""
        return max(0.0, self.deadline - time.monotonic())

    def report(self, phase: str, **info) -> None:
        """Send a progress update (phase + details) to the caller, if it asked for them."""
        if self.on_progress is not None:
            self.on_progress(phase, info)
