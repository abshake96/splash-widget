"""Panel lifecycle tests with fake AppKit/window objects."""

import unittest
from types import SimpleNamespace
from unittest import mock

from splash_widget.__main__ import SplashWidgetApp
from splash_widget.panel import StatsPanel, _panel_top_y
from splash_widget.panel_views import CloseButtonView


class _FakeWindow:
    def __init__(self):
        self.visible = True
        self.open_calls = 0
        self.alpha_value = 1.0
        self.frame_value = SimpleNamespace(
            origin=SimpleNamespace(x=0.0, y=0.0),
            size=SimpleNamespace(width=100.0, height=100.0),
        )

    def isVisible(self):
        return self.visible

    def frame(self):
        return self.frame_value

    def alphaValue(self):
        return self.alpha_value

    def setFrame_display_(self, rect, _flag):
        self.frame_value = rect

    def setAlphaValue_(self, alpha):
        self.alpha_value = alpha

    def orderFront_(self, _sender):
        self.visible = True
        self.open_calls += 1

    def orderOut_(self, _sender):
        self.visible = False


class _FakeEvent:
    def __init__(self, window):
        self._window = window

    def window(self):
        return self._window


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
        panel._content = object()
        panel._active_tweens = []
        panel.anchor_x = None
        panel.status_window = None
        return panel

    def test_close_hides_window(self):
        panel = self._panel()
        panel.close()
        self.assertFalse(panel._window.visible)

    def test_close_button_mouse_down_closes(self):
        controller = mock.Mock()
        view = CloseButtonView.alloc().initWithController_(controller)
        view.mouseDown_(None)
        controller.close.assert_called_once_with()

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

    def test_outside_click_does_not_close_visible_panel(self):
        panel = self._panel()
        panel.status_window = _FakeWindow()
        event = _FakeEvent(_FakeWindow())

        result = panel._handle_mouse_down(event)

        self.assertIs(result, event)
        self.assertTrue(panel._window.visible)

    def test_stats_toggle_leaves_visible_panel_open(self):
        panel = self._panel()
        with mock.patch.object(StatsPanel, "_ensure_window"), mock.patch(
            "splash_widget.panel.build_provider_panel"
        ):
            panel.toggle(provider_states={}, provider_trackers={})

        self.assertTrue(panel._window.visible)

    def test_closed_panel_can_be_reopened(self):
        panel = self._panel()
        panel._window.visible = False
        with mock.patch.object(StatsPanel, "_ensure_window"), mock.patch(
            "splash_widget.panel.build_provider_panel"
        ), mock.patch.object(StatsPanel, "_activate_app"), mock.patch.object(
            StatsPanel, "_anchor_origin", return_value=(0.0, 0.0)
        ), mock.patch.object(StatsPanel, "_tween"):
            panel.toggle(provider_states={}, provider_trackers={})

        self.assertTrue(panel._window.visible)
        self.assertEqual(panel._window.open_calls, 1)

    def test_stats_callback_delegates_without_close_guard(self):
        class Panel:
            def __init__(self):
                self.toggle_calls = 0

            def toggle(self, *args, **kwargs):
                self.toggle_calls += 1

        app = object.__new__(SplashWidgetApp)
        app.panel = Panel()
        app.provider_states = {}
        app.provider_trackers = {}
        app._toggle_panel()
        self.assertEqual(app.panel.toggle_calls, 1)


if __name__ == "__main__":
    unittest.main()
