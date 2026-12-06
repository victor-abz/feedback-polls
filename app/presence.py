"""Who is looking at a presentation right now: device tokens seen polling, kept in memory."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

logger = logging.getLogger(__name__)

# Upper bound per presentation, so a flood of made-up tokens cannot grow memory without limit.
MAX_DEVICES = 5000


class Presence:
    """Per-presentation map of device token -> last time seen; entries expire after `ttl`."""

    def __init__(self, ttl: float = 20.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl = ttl
        self.clock = clock
        self._seen: dict[int, dict[str, float]] = {}
        self._lock = threading.Lock()

    def _prune(self, pid: int, stamp: float) -> dict[str, float]:
        devices = self._seen.get(pid, {})
        stale = [device for device, seen in devices.items() if stamp - seen >= self.ttl]
        for device in stale:
            del devices[device]
        if not devices:
            self._seen.pop(pid, None)
        return devices

    def touch(self, pid: int, device: str) -> None:
        stamp = self.clock()
        with self._lock:
            devices = self._seen.setdefault(pid, {})
            if device not in devices and len(devices) >= MAX_DEVICES:
                devices = self._prune(pid, stamp)
                if len(devices) >= MAX_DEVICES:
                    return
                self._seen[pid] = devices
            devices[device] = stamp

    def count(self, pid: int) -> int:
        with self._lock:
            return len(self._prune(pid, self.clock()))

    def forget(self, pid: int) -> None:
        with self._lock:
            self._seen.pop(pid, None)
