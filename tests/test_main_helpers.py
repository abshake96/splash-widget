"""Unit tests for SplashWidgetApp._drain / _set_glyph state transitions.

No GUI, no rumps.run: rumps.App.__init__ wires up NSApplication/menu state
and SplashWidgetApp.__init__ additionally starts the poller thread and reads
NSUserDefaults, so these tests build the instance with object.__new__ and
set only the attributes _drain/_set_glyph touch. render_glyph is stubbed so
no NSImage rasterization happens.
"""

import threading
import unittest
from unittest import mock

from splash_widget.client import parse_status
from splash_widget.__main__ import SplashWidgetApp
from splash_widget.rates import RateTracker

METRICS_1 = {
    "prefill_input_tokens": 1000,
    "prefill_wall_ms": 1000.0,
    "decode_output_tokens": 200,
    "decode_wall_ms": 2000.0,
}
METRICS_2 = {
    "prefill_input_tokens": 1500,   # +500 tok / +0.5 s -> 1000 tok/s
    "prefill_wall_ms": 1500.0,
    "decode_output_tokens": 260,    # +60 tok / +2 s -> 30 tok/s
    "decode_wall_ms": 4000.0,
}


class _StubNSApp:
    """Minimal stand-in for rumps' NSApplication bridge."""

    def __init__(self):
        self._app = {}
        self.icon_calls = 0

    def setStatusBarIcon(self):
        self.icon_calls += 1


class _StubPanel:
    def __init__(self):
        self.refreshes = []

    def refresh(self, rates, tracker):
        self.refreshes.append(rates)


def _make_app():
    app = object.__new__(SplashWidgetApp)
    app.tracker = RateTracker()
    app.server_up = False
    app.panel = _StubPanel()
    app._pending = []
    app._pending_lock = threading.Lock()
    app._glyph_signature = None
    app._nsapp = _StubNSApp()
    return app


class DrainTests(unittest.TestCase):
    def test_empty_queue_is_noop(self):
        app = _make_app()
        app._drain(None)  # must not raise or mutate state
        self.assertFalse(app.server_up)
        self.assertEqual(app.panel.refreshes, [])
        self.assertEqual(app._nsapp.icon_calls, 0)

    def test_none_status_marks_down_and_renders_unknown_glyph(self):
        app = _make_app()
        with mock.patch("splash_widget.__main__.render_glyph") as render:
            app._pending = [None]
            app._drain(None)
        self.assertFalse(app.server_up)
        render.assert_called_once_with(None, None)
        self.assertEqual(app.panel.refreshes, [])

    def test_status_marks_up_computes_rates_and_refreshes_panel(self):
        app = _make_app()
        with mock.patch("splash_widget.__main__.render_glyph"):
            app._pending = [parse_status({"metrics": METRICS_1})]
            app._drain(None)
            app._pending = [parse_status({"metrics": METRICS_2})]
            app._drain(None)
        self.assertTrue(app.server_up)
        self.assertEqual(len(app.panel.refreshes), 2)
        rates = app.panel.refreshes[-1]
        self.assertAlmostEqual(rates.prefill_live, 1000.0, places=3)
        self.assertAlmostEqual(rates.decode_live, 30.0, places=3)
        # Panel refresh must receive the live tracker instance.
        self.assertIs(app.panel.refreshes[-1], rates)

    def test_down_to_up_transition_repaints_glyph(self):
        app = _make_app()
        with mock.patch("splash_widget.__main__.render_glyph") as render:
            app._pending = [None]
            app._drain(None)
            # Two status ticks: the first has no deltas (rates still unknown
            # -> "–" glyph, signature-deduped), the second yields live rates.
            app._pending = [parse_status({"metrics": METRICS_1})]
            app._drain(None)
            app._pending = [parse_status({"metrics": METRICS_2})]
            app._drain(None)
        self.assertTrue(app.server_up)
        self.assertEqual(render.call_count, 2)  # down tick + real-rates tick
        self.assertEqual(render.call_args_list[0], mock.call(None, None))

    def test_newest_status_wins(self):
        app = _make_app()
        stale = parse_status({"metrics": METRICS_1})
        fresh = parse_status({"metrics": METRICS_2})
        with mock.patch("splash_widget.__main__.render_glyph"):
            app._pending = [stale, fresh]
            app._drain(None)
        # pop() takes the newest (last queued); one drain, one refresh.
        self.assertEqual(app._pending, [stale])
        self.assertEqual(len(app.panel.refreshes), 1)


class SetGlyphSignatureGateTests(unittest.TestCase):
    def test_identical_signature_skips_rerender(self):
        app = _make_app()
        with mock.patch("splash_widget.__main__.render_glyph") as render:
            app._set_glyph(0.0, 12.0)
            app._set_glyph(0.0, 12.0)
            self.assertEqual(render.call_count, 1)
            app._set_glyph(0.0, 13.0)
            self.assertEqual(render.call_count, 2)
        # Each accepted repaint pushes an NSImage and asks rumps to apply it.
        self.assertIn("_icon_nsimage", app._nsapp._app)
        self.assertEqual(app._nsapp.icon_calls, 2)


if __name__ == "__main__":
    unittest.main()
