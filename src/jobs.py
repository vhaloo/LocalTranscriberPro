"""Cooperative cancellation shared by inference, downloads and the interface."""

from __future__ import annotations

import math
import threading


def batch_ranges(durations):
    """Weight each job by known media duration. Give unknown files a fair share."""
    known = [d for d in durations if d and math.isfinite(d) and d > 0]
    typical = sum(known) / len(known) if known else 1
    weights = [d if d and math.isfinite(d) and d > 0 else typical for d in durations]
    total = sum(weights)
    start, result = 0.0, []
    for weight in weights:
        result.append((start / total, weight / total))
        start += weight
    return result


class JobCancelled(Exception):
    """The user cancelled a job; completed outputs remain available."""


def check_cancelled(event: threading.Event | None) -> None:
    if event is not None and event.is_set():
        raise JobCancelled("Transcription cancelled")
