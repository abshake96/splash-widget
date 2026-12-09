"""Unit tests for the poller thread (no server: fetch_status is faked).

All tests use tiny intervals and stop the poller promptly; total runtime < 2 s.
"""

import threading
import time
import unittest

from splash_widget import poller as poller_mod
from splash_widget.client import Status
from splash_widget.poller import Poller


def make_status() -> Status:
    # Status() takes no required fields; keep construction resilient to
    # field-set changes (the DTO is owned by another module).
    return Status()


class _FakeFetcher:
    """Stand-in for splash_widget.poller.fetch_status."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.down = False
        self.calls = 0

    def __call__(self, port: int):
        with self.lock:
            self.calls += 1
            down = self.down
        return None if down else make_status()


class _StopSpy:
    """Drop-in for threading.Event that records every wait() timeout.

    instant=True makes wait() return immediately so the backoff sequence can
    be observed without sleeping; a SAFETY_CAP guarantees the worker thread
    blocks (never busy-spins) even if a test's expectations are never met.
    """

    SAFETY_CAP = 100_000

    def __init__(self, instant: bool = False) -> None:
        self._event = threading.Event()
        self.waits: list[float] = []
        self.instant = instant

    def set(self) -> None:
        self._event.set()

    def is_set(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout=None) -> bool:
        self.waits.append(timeout)
        if self.instant and len(self.waits) <= self.SAFETY_CAP:
            return False
        return self._event.wait(timeout)


class PollerTests(unittest.TestCase):
    def setUp(self):
        self.pollers: list[Poller] = []

    def tearDown(self):
        for p in self.pollers:
            p.stop()
            if p._thread is not None:
                p._thread.join(timeout=2)

    def _patch_fetch(self, fetcher) -> None:
        self.addCleanup(setattr, poller_mod, "fetch_status", poller_mod.fetch_status)
        poller_mod.fetch_status = fetcher

    def _start(self, fetcher, interval: float = 0.01, spy: _StopSpy | None = None):
        self._patch_fetch(fetcher)
        ticks: list = []
        p = Poller(port_provider=lambda: 8002, on_tick=ticks.append, interval=interval)
        if spy is not None:
            p._stop = spy
        self.pollers.append(p)
        p.start()
        return p, ticks

    def _wait_until(self, pred, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if pred():
                return
            time.sleep(0.002)
        self.fail("condition not met within timeout")

    def test_successful_tick_calls_on_tick_with_status(self):
        fetcher = _FakeFetcher()
        _, ticks = self._start(fetcher)
        self._wait_until(lambda: len(ticks) >= 2)
        self.assertTrue(all(isinstance(t, Status) for t in ticks))
        self.assertGreaterEqual(fetcher.calls, len(ticks))

    def test_down_transition_emits_single_none_then_quiet_until_recovery(self):
        fetcher = _FakeFetcher()
        _, ticks = self._start(fetcher)

        # Up phase: at least one Status tick.
        self._wait_until(lambda: any(isinstance(t, Status) for t in ticks))

        # Go down: exactly one None tick on the transition.
        with fetcher.lock:
            fetcher.down = True
        self._wait_until(lambda: any(t is None for t in ticks))
        down_count = len(ticks)
        # Stay quiet while the server remains down.
        time.sleep(0.1)
        self.assertEqual(ticks.count(None), 1, "None tick only on the transition")
        self.assertEqual(len(ticks), down_count, "no further ticks while down")

        # Recovery: a Status tick resumes, still only the original None.
        with fetcher.lock:
            fetcher.down = False
        self._wait_until(lambda: sum(1 for t in ticks if isinstance(t, Status)) >= 2)
        self.assertEqual(ticks.count(None), 1)
        # First tick is a Status (we started up), then None, then Status again.
        self.assertIsInstance(ticks[0], Status)
        self.assertIsNone(ticks[1])
        self.assertIsInstance(ticks[2], Status)

    def test_backoff_doubles_and_caps_at_ten_seconds(self):
        fetcher = _FakeFetcher()
        with fetcher.lock:
            fetcher.down = True
        interval = 0.01
        spy = _StopSpy(instant=True)
        p, ticks = self._start(fetcher, interval=interval, spy=spy)
        # Wait for enough waits to pass the 10 s cap (0.01 * 2**11 > 10).
        # Bounded deadline; the spy's SAFETY_CAP guarantees thread termination
        # even if this predicate never fires.
        self._wait_until(lambda: len(spy.waits) >= 14)
        # Freeze a snapshot BEFORE asserting: the worker thread may still be
        # appending, so never iterate the live list.
        waits = spy.waits[:20]
        p.stop()
        p._thread.join(timeout=2)

        self.assertEqual(len(waits), 20)
        self.assertEqual(waits[0], interval * 2, "first backoff is 2x interval")
        for i, w in enumerate(waits):
            expected = min(interval * 2 ** (i + 1), 10.0)
            self.assertAlmostEqual(w, expected, msg=f"waits[{i}]=={w}")
        self.assertEqual(waits[-1], 10.0, "backoff capped at 10 s")
        # Backoff growth alone must not re-emit the None tick.
        self.assertEqual(ticks.count(None), 1)

    def test_backoff_resets_after_recovery(self):
        fetcher = _FakeFetcher()
        with fetcher.lock:
            fetcher.down = True
        interval = 0.01
        spy = _StopSpy(instant=True)
        p, _ = self._start(fetcher, interval=interval, spy=spy)
        # Run until the backoff reaches the cap. Down waits are 2x, 4x, ...
        # so they are never == interval; a wait of exactly `interval` can
        # only come from the up branch (backoff reset to self.interval).
        self._wait_until(lambda: any(w >= 10.0 for w in spy.waits))
        with fetcher.lock:
            fetcher.down = False
        self._wait_until(lambda: any(w == interval for w in spy.waits))
        p.stop()
        p._thread.join(timeout=2)

    def test_interval_hot_change_applies_from_next_tick(self):
        entered = threading.Event()
        release = threading.Event()
        calls: list[int] = []

        def fake(port: int):
            calls.append(port)
            if len(calls) == 2:
                entered.set()
                release.wait(2)
            return make_status()

        self._patch_fetch(fake)
        spy = _StopSpy()
        # Gate the 2nd fetch so the interval change between wait 1 and wait 2
        # is deterministic: wait 1 is recorded before the 2nd fetch is called.
        p, _ = self._start(fake, interval=0.02, spy=spy)
        self.assertTrue(entered.wait(2), "poller did not reach the second fetch")
        p.interval = 0.05
        release.set()
        self._wait_until(lambda: len(spy.waits) >= 2)
        p.stop()
        p._thread.join(timeout=2)

        self.assertEqual(spy.waits[0], 0.02, "first wait used the original interval")
        self.assertEqual(spy.waits[1], 0.05, "changed interval applies from next tick")


if __name__ == "__main__":
    unittest.main()
