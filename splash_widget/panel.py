"""Click-to-expand stats panel window (PyObjC/AppKit), oMLX-style.

Owns the window lifecycle: create, anchor under the status item, tween
open/close, and close-on-resign. The view layer (PanelView, SparklineView,
DotView, build_provider_panel) lives in ``panel_views.py``.

PyObjC notes learned the hard way:
- NSPopover silently no-ops from an unbundled Python process here, so the
  panel is a borderless transparent NSWindow whose content view draws a
  translucent rounded-rect background.
- The status-bar window's frame is degenerate on this macOS, so the panel uses
  the recorded status-item click x for horizontal anchoring and screen/status-
  bar geometry for vertical placement.
"""

from __future__ import annotations

import objc
import time
from AppKit import (
    NSColor,
    NSEvent,
    NSMakeRect,
)
from Foundation import NSObject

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


class _ResignKeyTarget(NSObject):
    """Closes the panel when the user clicks anywhere else (transient-like)."""

    def initWithController_(self, controller):
        self = objc.super(_ResignKeyTarget, self).init()
        if self is not None:
            self._controller = controller
        return self

    def windowDidResignKey_(self, _notification) -> None:
        self._controller.close()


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
        self._resign_target = None
        self._close_timer = None
        self._local_monitor = None
        self._global_monitor = None
        self._mouse_handler = None
        self.status_window = None
        self._reopen_guard_until = 0.0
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
        # Close when the user clicks elsewhere (transient-like). Best-effort:
        # a failure here must never stop the window from showing.
        try:
            from Foundation import NSNotificationCenter

            self._resign_target = _ResignKeyTarget.alloc().initWithController_(self)
            NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
                self._resign_target,
                "windowDidResignKey:",
                "NSWindowDidResignKeyNotification",
                window,
            )
        except Exception:
            pass
        self._window = window
        self._install_click_monitors()

    def track_status_item(self, status_item) -> None:
        """Record the icon's click x while leaving AppKit's menu action intact."""
        button = status_item.button()
        self.status_window = button.window()
        self._install_click_monitors()

    def _install_click_monitors(self) -> None:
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
            # The resign observer remains as a best-effort fallback.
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

    def _handle_mouse_down(self, event):
        """Close on outside mouse-down without swallowing the event.

        Status-item clicks are recorded for anchoring and left to their normal
        AppKit actions. Panel and other outside clicks retain close behavior.
        """
        if self._same_window(event, self.status_window):
            try:
                self.anchor_x = self._mouse_location().x
            except Exception:
                pass
            return event
        if not self.is_visible():
            return event
        if self._same_window(event, self._window):
            return event

        try:
            point = NSEvent.mouseLocation()
            frame = self._window.frame()
            inside = (
                frame.origin.x <= point.x <= frame.origin.x + frame.size.width
                and frame.origin.y <= point.y <= frame.origin.y + frame.size.height
            )
            if inside:
                return event
        except Exception:
            pass
        self._reopen_guard_until = time.monotonic() + 0.35
        self.close()
        return event

    def consume_reopen_guard(self) -> bool:
        """Consume a monitor-close guard before the icon action reopens."""
        if time.monotonic() < self._reopen_guard_until:
            self._reopen_guard_until = 0.0
            return True
        self._reopen_guard_until = 0.0
        return False

    def is_visible(self) -> bool:
        return self._window is not None and self._window.isVisible()

    def refresh_providers(self, states, trackers) -> None:
        """Keep the provider panel in sync with the menu-bar glyph."""
        if self.is_visible():
            build_provider_panel(self._content, states, trackers)

    def toggle(self, *, provider_states, provider_trackers) -> None:
        self._ensure_window()
        build_provider_panel(
            self._content, provider_states, provider_trackers
        )

        window = self._window
        if window.isVisible():
            self._animate_close()
            return

        self._cancel_close_timer()
        from AppKit import NSApp

        NSApp.activateIgnoringOtherApps_(True)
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

    def _cancel_close_timer(self) -> None:
        if self._close_timer is not None:
            self._close_timer.stop()
            self._close_timer = None

    def _animate_close(self) -> None:
        """Fade + lift out, then order the window off screen on the run loop."""
        window = self._window
        if window is None or not window.isVisible():
            return
        self._cancel_close_timer()
        origin = window.frame().origin
        self._tween(window, from_origin=(origin.x, origin.y),
                    to_origin=(origin.x, origin.y + 8),
                    from_alpha=window.alphaValue(), to_alpha=0.0)

        def finish_close(_timer):
            self._close_timer = None
            if window.isVisible():
                window.orderOut_(None)

        import rumps

        timer = rumps.Timer(finish_close, 0.14)
        self._close_timer = timer
        timer.start()

    def close(self) -> None:
        self._cancel_close_timer()
        if self._window is not None and self._window.isVisible():
            self._window.orderOut_(None)
