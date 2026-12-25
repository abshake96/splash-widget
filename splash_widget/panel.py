"""Click-to-expand stats panel window (PyObjC/AppKit), oMLX-style.

Owns the window lifecycle: create, anchor under the status item, tween
open, and close immediately through the drawn X control. The view layer
(PanelView, SparklineView, DotView, CloseButtonView, build_provider_panel)
lives in ``panel_views.py``.

PyObjC notes learned the hard way:
- NSPopover silently no-ops from an unbundled Python process here, so the
  panel is a borderless transparent NSWindow whose content view draws a
  translucent rounded-rect background.
- The status-bar window's frame is degenerate on this macOS, so the panel uses
  the recorded status-item click x for horizontal anchoring and screen/status-
  bar geometry for vertical placement.
"""

from __future__ import annotations

from AppKit import (
    NSColor,
    NSEvent,
    NSMakeRect,
)

from .panel_views import (
    PROVIDER_PANEL_HEIGHT,
    PROVIDER_PANEL_WIDTH,
    PanelView,
    build_provider_panel,
)


def _panel_top_y(screen_top: float, visible_top: float, menu_bar_height: float,
                 gap: float = 2.0) -> float:
    """Place the panel below both the visible area and the menu bar.

    Do not infer menu-bar height from screen/visible-frame differences:
    some unbundled AppKit processes report identical frames.
    """
    return min(visible_top, screen_top - menu_bar_height) - gap


class StatsPanel:
    """Shows the stats panel on status-item click.

    Uses a borderless floating NSWindow rather than NSPopover: NSPopover's
    showRelativeToRect_ silently no-ops from an unbundled Python process in
    this PyObjC/macOS combination (verified: no exception, no delegate
    callbacks, isShown stays False), while a plain NSWindow presents fine.
    """

    def __init__(self, app) -> None:
        self.app = app
        self._window = None
        self._content = None
        # In-flight tween timers (rumps.Timer must stay referenced until done).
        self._active_tweens: list = []
        self._local_monitor = None
        self._global_monitor = None
        self._mouse_handler = None
        self.status_window = None
        # Screen x of the last click on the status button (set by the click
        # handler); the panel centers under it.
        self.anchor_x = None

    def _ensure_window(self) -> None:
        if self._window is not None:
            return
        from AppKit import NSWindow

        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, PROVIDER_PANEL_WIDTH, PROVIDER_PANEL_HEIGHT),
            0,  # NSBorderlessWindowMask
            2,  # NSBackingStoreBuffered
            False,
        )
        window.setReleasedWhenClosed_(False)
        window.setLevel_(3)  # NSFloatingWindowLevel
        # Transparent window: the masked PanelView paints the visible panel,
        # so the window's square bounds stay invisible.
        window.setOpaque_(False)
        window.setHasShadow_(True)
        window.setBackgroundColor_(NSColor.clearColor())
        self._content = PanelView.alloc().initWithFrame_(
            NSMakeRect(0, 0, PROVIDER_PANEL_WIDTH, PROVIDER_PANEL_HEIGHT)
        )
        window.setContentView_(self._content)
        self._window = window
        self._install_click_monitors()

    def track_status_item(self, status_item) -> None:
        """Record the icon's click x while leaving AppKit's menu action intact."""
        button = status_item.button()
        self.status_window = button.window()
        self._install_click_monitors()

    def _install_click_monitors(self) -> None:
        """Install non-intercepting monitors used only for anchor tracking."""
        if self._local_monitor is not None or self._global_monitor is not None:
            return
        from AppKit import NSLeftMouseDownMask

        def handle(event):
            return self._handle_mouse_down(event)

        self._mouse_handler = handle
        try:
            self._local_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                NSLeftMouseDownMask, handle
            )
            self._global_monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
                NSLeftMouseDownMask, handle
            )
        except Exception:
            # Anchor tracking is best-effort; the panel stays open until X.
            pass

    @staticmethod
    def _same_window(event, target) -> bool:
        if target is None:
            return False
        try:
            event_window = event.window()
            if event_window is target:
                return True
            return event.windowNumber() == target.windowNumber()
        except Exception:
            return False

    @staticmethod
    def _mouse_location():
        return NSEvent.mouseLocation()

    @staticmethod
    def _activate_app():
        from AppKit import NSApp

        NSApp.activateIgnoringOtherApps_(True)

    def _handle_mouse_down(self, event):
        """Record status-item clicks for anchoring; never close or swallow."""
        if self._same_window(event, self.status_window):
            try:
                self.anchor_x = self._mouse_location().x
            except Exception:
                pass
        return event

    def is_visible(self) -> bool:
        return self._window is not None and self._window.isVisible()

    def refresh_providers(self, states, trackers) -> None:
        """Keep the provider panel in sync with the menu-bar glyph."""
        if self.is_visible():
            build_provider_panel(
                self._content, states, trackers, close_controller=self
            )

    def toggle(self, *, provider_states, provider_trackers) -> None:
        self._ensure_window()
        build_provider_panel(
            self._content, provider_states, provider_trackers,
            close_controller=self,
        )

        window = self._window
        if window.isVisible():
            return

        self._activate_app()
        x, y = self._anchor_origin()

        # Pop-in: start transparent, a few points above the final spot, then
        # animate down + fade in via a short timer-driven tween (the
        # animator() proxy does not animate this borderless window reliably).
        width = window.frame().size.width
        height = window.frame().size.height
        window.setFrame_display_(NSMakeRect(x, y + 8, width, height), False)
        window.setAlphaValue_(0.0)
        window.orderFront_(None)
        self._tween(window, from_origin=(x, y + 8), to_origin=(x, y),
                    from_alpha=0.0, to_alpha=1.0)

    def _anchor_origin(self):
        """Bottom-left origin for the panel below the menu bar.

        The status-bar window's frame is degenerate on this macOS, so use the
        recorded status-item click x and screen/status-bar geometry for the
        vertical placement.
        """
        from AppKit import NSStatusBar, NSScreen

        screen = NSScreen.mainScreen()
        screen_frame = screen.frame()
        visible = screen.visibleFrame()
        screen_top = screen_frame.origin.y + screen_frame.size.height
        visible_top = visible.origin.y + visible.size.height
        try:
            menu_bar_height = float(NSStatusBar.systemStatusBar().thickness())
        except Exception:
            menu_bar_height = 24.0
        if menu_bar_height <= 0:
            menu_bar_height = 24.0

        width = self._window.frame().size.width
        height = self._window.frame().size.height
        if self.anchor_x is not None:
            cx = self.anchor_x
        else:
            # A Stats callback can arrive without a recorded icon click; use
            # the current pointer rather than jumping to the screen's right edge.
            try:
                cx = self._mouse_location().x
            except Exception:
                cx = screen_frame.origin.x + screen_frame.size.width - 40.0

        x = cx - width / 2.0
        # Keep the panel on-screen horizontally.
        x = max(screen_frame.origin.x + 4.0,
                min(x, screen_frame.origin.x + screen_frame.size.width - width - 4.0))
        y = _panel_top_y(screen_top, visible_top, menu_bar_height) - height
        return x, y

    def _tween(self, window, from_origin, to_origin, from_alpha, to_alpha, steps=6, dt=0.016):
        """Minimal frame-by-frame tween (animator() proxy is unreliable here).

        Uses a rumps.Timer so the Python callback is bridged to the main run
        loop; keep a reference so it isn't garbage collected mid-animation.
        """
        import rumps

        state = {"i": 0}

        def tick(timer):
            state["i"] += 1
            frac = min(state["i"] / steps, 1.0)
            e = 1 - (1 - frac) ** 2  # ease-out quad
            ox = from_origin[0] + (to_origin[0] - from_origin[0]) * e
            oy = from_origin[1] + (to_origin[1] - from_origin[1]) * e
            a = from_alpha + (to_alpha - from_alpha) * e
            window.setFrameOrigin_((ox, oy))
            window.setAlphaValue_(a)
            if frac >= 1.0:
                timer.stop()
                # Drop the reference so finished tweens don't pile up.
                if timer in self._active_tweens:
                    self._active_tweens.remove(timer)

        timer = rumps.Timer(tick, dt)
        self._active_tweens.append(timer)
        timer.start()

    def close(self) -> None:
        if self._window is not None and self._window.isVisible():
            self._window.orderOut_(None)
