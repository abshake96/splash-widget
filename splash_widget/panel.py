"""Click-to-expand stats panel window (PyObjC/AppKit), oMLX-style.

Owns the window lifecycle: create, anchor under the status item, tween
open/close, and close-on-resign. The view layer (PanelView, SparklineView,
DotView, build_panel) lives in ``panel_views.py``.

PyObjC notes learned the hard way:
- NSPopover silently no-ops from an unbundled Python process here, so the
  panel is a borderless transparent NSWindow whose content view draws a
  translucent rounded-rect background.
- The status-bar window's frame is degenerate on this macOS, so the panel is
  anchored to the click event's screen x instead.
"""

from __future__ import annotations

import objc
from AppKit import (
    NSColor,
    NSMakeRect,
)
from Foundation import NSObject

from .panel_views import HEIGHT, WIDTH, PanelView, build_panel
from .rates import Rates, RateTracker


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
        # Screen x of the last click on the status button (set by the click
        # handler); the panel centers under it.
        self.anchor_x = None

    def _ensure_window(self) -> None:
        if self._window is not None:
            return
        from AppKit import NSWindow

        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, WIDTH, HEIGHT),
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
            NSMakeRect(0, 0, WIDTH, HEIGHT)
        )
        window.setContentView_(self._content)
        # Close when the user clicks elsewhere (transient-like). Best-effort:
        # a failure here must never stop the window from showing.
        try:
            from Foundation import NSNotificationCenter

            NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
                _ResignKeyTarget.alloc().initWithController_(self),
                "windowDidResignKey:",
                "NSWindowDidResignKeyNotification",
                window,
            )
        except Exception:
            pass
        self._window = window

    def is_visible(self) -> bool:
        return self._window is not None and self._window.isVisible()

    def refresh(self, rates: Rates, tracker: RateTracker) -> None:
        """Rebuild content while visible so the panel stays in sync with
        the live menu-bar glyph (build_panel only ran on open before)."""
        if self.is_visible():
            build_panel(self._content, rates, tracker, "")

    def toggle(self, rates: Rates, tracker: RateTracker, status_extra: str = "") -> None:
        self._ensure_window()
        build_panel(self._content, rates, tracker, status_extra)

        window = self._window
        if window.isVisible():
            self._animate_close()
            return

        from AppKit import NSApp

        NSApp.activateIgnoringOtherApps_(True)
        x, y = self._anchor_origin()

        # Pop-in: start transparent, a few points above the final spot, then
        # animate down + fade in via a short timer-driven tween (the
        # animator() proxy does not animate this borderless window reliably).
        window.setFrame_display_(NSMakeRect(x, y + 8, WIDTH, HEIGHT), False)
        window.setAlphaValue_(0.0)
        window.orderFront_(None)
        self._tween(window, from_origin=(x, y + 8), to_origin=(x, y),
                    from_alpha=0.0, to_alpha=1.0)

    def _anchor_origin(self):
        """Bottom-left origin for the panel, centered under the status button.

        The status-bar window's frame is degenerate (height 0) on this macOS,
        so convertRectToScreen_ is useless. Instead: anchor horizontally to
        the click event's screen x (captured in the click handler) and place
        the panel just below the menu bar.
        """
        from AppKit import NSScreen

        screen_frame = NSScreen.mainScreen().frame()
        visible = NSScreen.mainScreen().visibleFrame()
        menu_bar_h = screen_frame.size.height - visible.size.height - visible.origin.y

        if self.anchor_x is not None:
            cx = self.anchor_x
        else:
            # Fallback (no click recorded): right edge of the menu bar.
            cx = screen_frame.origin.x + screen_frame.size.width - 40.0

        x = cx - WIDTH / 2.0
        # Keep the panel on-screen horizontally.
        x = max(screen_frame.origin.x + 4.0,
                min(x, screen_frame.origin.x + screen_frame.size.width - WIDTH - 4.0))
        y = screen_frame.origin.y + screen_frame.size.height - menu_bar_h - HEIGHT - 2.0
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

    def _animate_close(self) -> None:
        """Fade + lift out, then order the window off screen."""
        window = self._window
        if window is None or not window.isVisible():
            return
        origin = window.frame().origin
        self._tween(window, from_origin=(origin.x, origin.y),
                    to_origin=(origin.x, origin.y + 8),
                    from_alpha=window.alphaValue(), to_alpha=0.0)
        from Foundation import NSTimer

        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.14, window, "orderOut:", None, False
        )

    def close(self) -> None:
        if self._window is not None and self._window.isVisible():
            self._window.orderOut_(None)
