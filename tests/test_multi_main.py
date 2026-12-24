"""Multi-provider app drain/signature tests with AppKit rendering stubbed."""

import threading
import unittest
from unittest import mock

from splash_widget.__main__ import SplashWidgetApp
from splash_widget.providers import ProviderSnapshot, ProviderTracker


class _StubNSApp:
    def __init__(self):
        self._app = {}
        self.icon_calls = 0

    def setStatusBarIcon(self):
        self.icon_calls += 1


class _StubProviderPanel:
    def __init__(self):
        self.refreshes = []

    def refresh_providers(self, states, trackers):
        self.refreshes.append((states, trackers))


def _make_app():
    app = object.__new__(SplashWidgetApp)
    names = ("splash", "omlx", "strata")
    app.provider_trackers = {name: ProviderTracker(name) for name in names}
    app.provider_states = {
        name: app.provider_trackers[name].snapshot for name in names
    }
    app._provider_pending = {}
    app._pending_lock = threading.Lock()
    app._provider_glyph_signature = None
    app._nsapp = _StubNSApp()
    app.panel = _StubProviderPanel()
    return app


class _StubConfigWatcher:
    def __init__(self):
        self.changed = threading.Event()


class MultiProviderDrainTests(unittest.TestCase):
    def test_empty_provider_queue_is_noop(self):
        app = _make_app()
        with mock.patch("splash_widget.__main__.render_provider_glyph") as render:
            app._drain(None)
        render.assert_not_called()
        self.assertEqual(app.panel.refreshes, [])

    def test_config_watcher_reloads_only_on_change(self):
        app = _make_app()
        watcher = _StubConfigWatcher()
        app._config_watcher = watcher
        app._reload_config = mock.Mock()
        app._drain(None)
        app._reload_config.assert_not_called()
        watcher.changed.set()
        app._drain(None)
        app._reload_config.assert_called_once_with(force=True)

    def test_provider_update_updates_its_own_tracker_and_repaints(self):
        app = _make_app()
        snapshot = ProviderSnapshot(
            "strata", online=True, busy=True, prefill_live=12, decode_live=4,
            instance_id="boot-a",
        )
        app._provider_pending = {"strata": snapshot}
        with mock.patch("splash_widget.__main__.render_provider_glyph") as render:
            app._drain(None)
        self.assertTrue(app.provider_states["strata"].online)
        self.assertTrue(app.provider_states["strata"].busy)
        self.assertEqual(list(app.provider_trackers["strata"].prefill_history), [12.0])
        self.assertEqual(len(app.panel.refreshes), 1)
        render.assert_called_once()
        self.assertEqual(app._nsapp.icon_calls, 1)

    def test_newest_snapshot_per_provider_wins(self):
        app = _make_app()
        old = ProviderSnapshot("splash", online=True, prefill_live=1)
        fresh = ProviderSnapshot("splash", online=True, prefill_live=2)
        app._provider_pending = {"splash": old}
        app._provider_pending["splash"] = fresh
        with mock.patch("splash_widget.__main__.render_provider_glyph"):
            app._drain(None)
        self.assertEqual(app.provider_states["splash"].prefill_live, 2)
        self.assertEqual(app._provider_pending, {})

    def test_provider_glyph_signature_gate(self):
        app = _make_app()
        with mock.patch("splash_widget.__main__.render_provider_glyph") as render:
            app._set_provider_glyph()
            app._set_provider_glyph()
            self.assertEqual(render.call_count, 1)
            app.provider_states["splash"].busy = True
            app._set_provider_glyph()
            self.assertEqual(render.call_count, 2)


if __name__ == "__main__":
    unittest.main()
