"""Background polling thread for Splash's /status endpoint."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Callable, Optional

from .client import Status, parse_status

TIMEOUT = 2.0


def fetch_status(port: int, timeout: float = TIMEOUT) -> Optional[Status]:
    """One GET /status. Returns None on any failure (server down, bad JSON…)."""
    url = f"http://127.0.0.1:{port}/status"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return parse_status(json.loads(resp.read().decode("utf-8")))
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError):
        return None


class Poller:
    """Polls /status on a daemon thread; calls on_tick(status) in that thread.

    status is None when the server is unreachable. Backoff doubles to 10 s
    while unreachable; interval changes apply from the next tick.
    """

    def __init__(
        self,
        port_provider: Callable[[], int],
        on_tick: Callable[[Optional[Status]], None],
        interval: float = 1.0,
    ) -> None:
        self.port_provider = port_provider
        self.on_tick = on_tick
        self.interval = interval
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_up = True

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="splash-poller")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        backoff = self.interval
        while not self._stop.is_set():
            status = fetch_status(self.port_provider())
            if status is None:
                backoff = min(backoff * 2, 10.0)
                # Only emit a None tick on the transition to down, then stay quiet.
                if self._last_up:
                    self._last_up = False
                    self.on_tick(None)
                self._stop.wait(backoff)
                continue
            self._last_up = True
            backoff = self.interval
            self.on_tick(status)
            self._stop.wait(self.interval)