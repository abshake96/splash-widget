"""Threading tests for independent provider pollers (fakes only)."""

import threading
import time
import unittest

from splash_widget.provider_poller import ProviderPoller
from splash_widget.providers import ProviderConfig, ProviderSnapshot


class _FastAdapter:
    def fetch(self, config):
        return ProviderSnapshot(
            config.provider, online=True, busy=False, prefill_live=1, decode_live=2
        )


class _SlowAdapter:
    def __init__(self, started, release):
        self.started = started
        self.release = release

    def fetch(self, config):
        self.started.set()
        self.release.wait(2)
        return ProviderSnapshot(config.provider, online=True, busy=True)


class ProviderPollerTests(unittest.TestCase):
    def setUp(self):
        self.pollers = []

    def tearDown(self):
        for poller in self.pollers:
            poller.stop()
            poller.join()

    def test_slow_provider_does_not_block_another_provider(self):
        started = threading.Event()
        release = threading.Event()
        fast_tick = threading.Event()
        ticks = []
        config = ProviderConfig("splash", "http://127.0.0.1:8002")
        fast = ProviderPoller(
            "splash", _FastAdapter(), lambda: config,
            lambda snapshot: (ticks.append(snapshot), fast_tick.set()),
            interval=0.01,
        )
        slow_config = ProviderConfig("strata", "http://127.0.0.1:8000")
        slow = ProviderPoller(
            "strata", _SlowAdapter(started, release), lambda: slow_config,
            lambda snapshot: None, interval=0.01,
        )
        self.pollers.extend([slow, fast])
        slow.start()
        fast.start()
        self.assertTrue(started.wait(1), "slow adapter did not start")
        self.assertTrue(fast_tick.wait(1), "fast provider was blocked by slow provider")
        self.assertEqual(ticks[0].provider, "splash")
        release.set()

    def test_down_transition_is_emitted_once(self):
        class DownAdapter:
            def fetch(self, config):
                return ProviderSnapshot.failure(config.provider, "unreachable")

        ticks = []
        tick = threading.Event()
        config = ProviderConfig("omlx", "http://127.0.0.1:8000")
        poller = ProviderPoller(
            "omlx", DownAdapter(), lambda: config,
            lambda snapshot: (ticks.append(snapshot), tick.set()),
            interval=0.01,
        )
        self.pollers.append(poller)
        poller.start()
        self.assertTrue(tick.wait(1), "down transition was not emitted")
        time.sleep(0.08)
        self.assertEqual(len(ticks), 1)


if __name__ == "__main__":
    unittest.main()
