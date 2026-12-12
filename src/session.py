"""Thread-safe commands and review overlays for one recording session.

The audio worker owns inference. UI language changes are consumed between
complete turns, and edits are reapplied to worker snapshots by stable ID.
"""
from __future__ import annotations

import copy
import threading
from uuid import uuid4


def identified(segments):
    seen = set()
    result = []
    for item in segments:
        key = item.get("segment_id")
        if not isinstance(key, str) or not key or key in seen:
            key = uuid4().hex
        seen.add(key)
        result.append(dict(item, segment_id=key))
    return result


class SessionController:
    def __init__(self):
        self._lock = threading.RLock()
        self.languages = None
        self.edits = {}
        self.extras = []
        self.marks = {}
        self.generation = 0

    def configure_languages(self, target, partner=None, third=None):
        if not target or target == partner:
            raise ValueError("Choose two different conversation languages")
        with self._lock:
            self.languages = (target, partner, third)
            self.generation += 1

    def language_command(self, generation):
        with self._lock:
            return (self.generation, self.languages) if generation != self.generation else (generation, None)

    def correct(self, item):
        if not item.get("segment_id"):
            raise ValueError("A reviewed segment needs a stable ID")
        with self._lock:
            self.edits[item["segment_id"]] = copy.deepcopy(item)

    def bookmark(self, key, value):
        with self._lock:
            self.marks[key] = bool(value)

    def _effective(self, item):
        key = item.get("segment_id")
        value = self.edits.get(key, item)
        return dict(value, bookmark=self.marks[key]) if key in self.marks else value

    def append_delta(self, previous, incoming):
        """Copy only a verified suffix. Fall back for edits, earlier changes or late arrivals."""
        with self._lock:
            count = len(previous)
            if self.extras or len(incoming) < count:
                return None
            if self.edits or self.marks:
                if any(self._effective(incoming[i]) != before for i, before in enumerate(previous)):
                    return None
                delta = [self._effective(row) for row in incoming[count:]]
            elif incoming[:count] != previous:
                return None
            else:
                delta = incoming[count:]
            last = previous[-1].get("start", 0) if previous else 0
            for item in delta:
                start = item.get("start", 0)
                if start < last:
                    return None
                last = start
            return copy.deepcopy(delta)

    def snapshot(self, segments):
        with self._lock:
            ids = {item.get("segment_id") for item in segments}
            values = [*segments, *(item for item in self.extras if item["segment_id"] not in ids)]
            values.sort(key=lambda item: item.get("start", 0))
            return [copy.deepcopy(self._effective(item)) for item in values]

    def add_reply(self, item):
        with self._lock:
            self.extras.append(copy.deepcopy(item))


class PreviewScheduler:
    """Only preview idle inference capacity; final audio always has priority."""
    def __init__(self, interval=2.5):
        self.interval, self.last, self.duration, self.cost = interval, 0.0, 0.0, 0.0

    def due(self, now, seconds, pending=0):
        return (pending == 0 and seconds >= 1.5 and seconds > self.duration + 0.8
                and now - self.last >= max(self.interval, self.cost * 2))

    def completed(self, now, seconds, cost):
        self.last, self.duration, self.cost = now, seconds, cost

    def reset_turn(self):
        self.duration = 0.0
