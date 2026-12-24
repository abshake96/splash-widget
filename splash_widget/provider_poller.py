"""Independent background poller for one provider adapter.

Each provider gets its own daemon thread and backoff state.  A slow remote
Strata request therefore cannot hold up Splash or oMLX.
"""

from __future__ import annotations

import threading
from typing import Callable, Optional

from .providers import ProviderConfig, ProviderSnapshot


class ProviderPoller:
    def __init__(
        self,
        provider: str,
        adapter,
        config_provider: Callable[[], ProviderConfig],
        on_tick: Callable[[ProviderSnapshot], None],
        interval: float = 1.0,
    ) -> None:
        self.provider = provider
        self.adapter = adapter
        self.config_provider = config_provider
        self.on_tick = on_tick
        self.interval = interval
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_up = True

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, daemon=True, name=f"{self.provider}-poller"
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float = 2.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _run(self) -> None:
        backoff = self.interval
        while not self._stop.is_set():
            config = self.config_provider()
            if config is None or not config.enabled:
                snapshot = ProviderSnapshot.failure(self.provider, "disabled")
                reachable = False
            else:
                try:
                    snapshot = self.adapter.fetch(config)
                except Exception:
                    # A malformed provider response must not kill the worker.
                    snapshot = ProviderSnapshot.failure(self.provider, "adapter_error")
                reachable = snapshot.online or snapshot.auth_required

            if reachable:
                self._last_up = True
                backoff = self.interval
                self.on_tick(snapshot)
                self._stop.wait(self.interval)
                continue

            # Emit only the success -> failure transition.  While down, back
            # off independently instead of repeatedly queueing identical UI
            # updates.
            if self._last_up:
                self._last_up = False
                self.on_tick(snapshot)
            backoff = min(backoff * 2, 10.0)
            self._stop.wait(backoff)
