"""Panel close-lifecycle tests with fake AppKit/timer objects."""

import time
import unittest
from types import SimpleNamespace
from unittest import mock

from splash_widget.__main__ import SplashWidgetApp
from splash_widget.panel import StatsPanel, _panel_top_y


class _FakeWindow:
    def __init__(self):
        self.visible = True
        self.frame_value = SimpleNamespace(
            origin=SimpleNamespace(x=0.0, y=0.0),
            size=SimpleNamespace(width=100.0, height=100.0),
        )

    def isVisible(self):
        return self.visible

    def frame(self):
        return self.frame_value

    def alphaValue(self):
        return 1.0

    def orderOut_(self, _sender):
        self.visible = False


class _FakeEvent:
    def __init__(self, window):
        self._window = window

    def window(self):
        return self._window


class _FakeTimer:
    def __init__(self, callback, _interval):
        self.callback = callback
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


class PanelLifecycleTests(unittest.TestCase):
    def test_panel_top_is_below_visible_area_and_menu_bar(self):
        # Normal visible frame: stay just below the visible top.
        self.assertEqual(_panel_top_y(1329.0, 1290.0, 22.0), 1288.0)
        # If visibleFrame incorrectly equals the full screen, still stay below
        # the actual status bar instead of opening at the screen's top edge.
        self.assertEqual(_panel_top_y(1329.0, 1329.0, 22.0), 1305.0)

    def _panel(self):
        panel = object.__new__(StatsPanel)
        panel._window = _FakeWindow()
        panel._close_timer = None
        panel._active_tweens = []
        panel.anchor_x = None
        return panel

    def test_close_cancels_pending_timer_and_hides_window(self):
        panel = self._panel()
        timer = _FakeTimer(lambda _timer: None, 0.14)
        panel._close_timer = timer
        panel.close()
        self.assertTrue(timer.stopped)
        self.assertIsNone(panel._close_timer)
        self.assertFalse(panel._window.visible)

    def test_animated_close_uses_cancellable_run_loop_timer(self):
        panel = self._panel()
        timers = []

        def timer_factory(callback, interval):
            timer = _FakeTimer(callback, interval)
            timers.append(timer)
            return timer

        with mock.patch.object(StatsPanel, "_tween", return_value=None), mock.patch(
            "rumps.Timer", side_effect=timer_factory
        ):
            panel._animate_close()
            self.assertEqual(len(timers), 1)
            self.assertTrue(timers[0].started)
            timers[0].callback(None)
        self.assertFalse(panel._window.visible)
        self.assertIsNone(panel._close_timer)
    def test_status_item_click_records_anchor_without_closing(self):
        panel = self._panel()
        panel._window.visible = False
        status_window = _FakeWindow()
        panel.status_window = status_window
        event = _FakeEvent(status_window)
        point = SimpleNamespace(x=1234.5, y=1300.0)

        with mock.patch.object(StatsPanel, "_mouse_location", return_value=point):
            result = panel._handle_mouse_down(event)

        self.assertIs(result, event)
        self.assertEqual(panel.anchor_x, 1234.5)
        self.assertFalse(panel._window.visible)

    def test_reopen_guard_is_consumed_only_once(self):
        panel = self._panel()
        panel._reopen_guard_until = time.monotonic() + 1.0
        self.assertTrue(panel.consume_reopen_guard())
        self.assertFalse(panel.consume_reopen_guard())

    def test_icon_action_does_not_reopen_after_monitor_close(self):
        class GuardPanel:
            def __init__(self):
                self.toggle_calls = 0

            def consume_reopen_guard(self):
                return True

            def toggle(self, *args, **kwargs):
                self.toggle_calls += 1

        app = object.__new__(SplashWidgetApp)
        app.panel = GuardPanel()
        app._toggle_panel()
        self.assertEqual(app.panel.toggle_calls, 0)


if __name__ == "__main__":
    unittest.main()
