"""splash-widget entry point: menu-bar P/T readout for the Splash engine.

Run:  .venv/bin/python -m splash_widget

Interaction (oMLX-style):
  left click  -> panel with live/avg rates + sparklines
  right click -> menu (server info, refresh interval, port, quit)
"""

from __future__ import annotations

import threading

import rumps
from AppKit import (
    NSApp,
    NSEventTypeRightMouseDown,
)
from Foundation import NSObject

from .discovery import discover_ports
from .glyph import format_tps, render_glyph
from .poller import Poller
from .panel import StatsPanel
from .rates import RateTracker

INTERVALS = [0.5, 1.0, 2.0, 3.0]
DEFAULT_INTERVAL = 1.0
DRAIN_INTERVAL = 0.15  # main-thread UI refresh from the poller queue


def valid_port(stored) -> bool:
    """True if a value persisted in NSUserDefaults is a usable port.

    Pure validation extracted from _load_port so it is unit-testable.
    NB: only plain Python values are checked; an NSNumber round-tripped
    through NSUserDefaults bridges to int/float on access (test with plain
    values, per tests/test_settings.py).
    """
    return isinstance(stored, int) and 0 < stored <= 65535


def valid_interval(stored) -> bool:
    """True if a value persisted in NSUserDefaults is a known interval."""
    return isinstance(stored, float) and stored in INTERVALS


class _ClickTarget(NSObject):
    """ObjC target for the status-item button (installed after launch).

    Must subclass NSObject: ObjC sendAction:to: silently drops messages
    aimed at plain Python objects, so clicks never arrived.
    """

    def initWithOuter_(self, outer):
        import objc

        self = objc.super(_ClickTarget, self).init()
        if self is not None:
            self._outer = outer
        return self

    def click_(self, _sender) -> None:
        event = NSApp.currentEvent()
        if event is not None and event.type() == NSEventTypeRightMouseDown:
            self._outer._show_menu()
        else:
            # The click event gives the button's exact screen position; the
            # status-bar window's own frame is degenerate and can't tell us.
            from AppKit import NSEvent

            self._outer.panel.anchor_x = NSEvent.mouseLocation().x
            self._outer._toggle_panel()


class SplashWidgetApp(rumps.App):
    def __init__(self) -> None:
        super().__init__("Splash", title="–", quit_button=None)
        self.tracker = RateTracker()
        self.port: int = self._load_port()
        self.interval: float = self._load_interval()
        self.server_up = False
        self.panel = StatsPanel(self)

        self._pending: list = []
        self._pending_lock = threading.Lock()
        self._glyph_signature = None
        self._status_item = None
        self._click_target = None

        self.build_menu()
        self.poller = Poller(lambda: self.port, self._on_tick, self.interval)
        self.poller.start()

        # Timers only fire once .start() is called, and a Timer's NSTimer is
        # bound to the run loop that calls start(). We start both in run()
        # below, on the main run loop, so the status item exists first.
        self._setup_timer = rumps.Timer(self._post_launch, 0.05)
        self._drain_timer = rumps.Timer(self._drain, DRAIN_INTERVAL)

    def run(self, **options):
        # Start our timers on the main run loop (super().run() blocks here).
        self._setup_timer.start()
        super().run(**options)

    # -- settings ------------------------------------------------------------

    @property
    def _defaults(self):
        from Foundation import NSUserDefaults

        return NSUserDefaults.standardUserDefaults()

    def _load_port(self) -> int:
        stored = self._defaults.objectForKey_("splashWidgetPort")
        if valid_port(stored):
            return stored
        return discover_ports()[0]

    def _load_interval(self) -> float:
        stored = self._defaults.objectForKey_("splashWidgetInterval")
        if valid_interval(stored):
            return stored
        return DEFAULT_INTERVAL

    def _save(self, key: str, value) -> None:
        self._defaults.setObject_forKey_(value, key)
        self._defaults.synchronize()

    # -- menu ------------------------------------------------------------------

    def build_menu(self) -> None:
        self.menu = [
            rumps.MenuItem("Server", callback=self._noop),
            None,
            rumps.MenuItem("Refresh", callback=self._noop),
            rumps.MenuItem("Port…", callback=self._set_port),
            None,
            rumps.MenuItem("Quit", callback=self._quit),
        ]
        self._sync_server_label()
        self._sync_refresh_menu()

    @staticmethod
    def _noop(_sender) -> None:
        pass

    def _sync_server_label(self) -> None:
        self.menu["Server"].title = f"Server: 127.0.0.1:{self.port}"

    def _sync_refresh_menu(self) -> None:
        refresh = self.menu["Refresh"]
        # rumps creates a MenuItem's submenu lazily on first child add;
        # clear() on a childless item crashes, so guard it.
        if getattr(refresh, "_menu", None) is not None:
            refresh.clear()
        for value in INTERVALS:
            item = rumps.MenuItem(f"{value:g} s", callback=self._make_interval_cb(value))
            item.state = 1 if abs(self.interval - value) < 1e-9 else 0
            refresh.add(item)

    def _make_interval_cb(self, value: float):
        def cb(_sender) -> None:
            self.interval = value
            self.poller.interval = value
            self._save("splashWidgetInterval", value)
            self._sync_refresh_menu()

        return cb

    def _set_port(self, _sender) -> None:
        response = rumps.Window(
            message="Splash server port",
            title="splash-widget",
            defaultText=str(self.port),
            dimensions=(200, 24),
        ).run()
        if not response.clicked:
            return
        try:
            port = int(response.text.strip())
            if not (1 <= port <= 65535):
                raise ValueError
        except ValueError:
            rumps.alert("Invalid port.", ok="OK")
            return
        self.port = port
        self.tracker.reset()
        self._save("splashWidgetPort", port)
        self._sync_server_label()

    def _quit(self, _sender) -> None:
        self.panel.close()
        self.poller.stop()
        rumps.quit_application()

    # -- polling -----------------------------------------------------------------

    def _on_tick(self, status) -> None:
        """Called on the poller thread; queue for the main-thread drainer."""
        with self._pending_lock:
            self._pending = [status]  # keep only the newest

    def _drain(self, _timer) -> None:
        with self._pending_lock:
            if not self._pending:
                return
            status = self._pending.pop()
        if status is None:
            self.server_up = False
            self._set_glyph(None, None)
            return
        rates = self.tracker.update(status)
        self.server_up = True
        self._set_glyph(rates.prefill_live, rates.decode_live)
        # Keep an open panel in sync with the live numbers.
        self.panel.refresh(rates, self.tracker)

    def _set_glyph(self, prefill, decode) -> None:
        """Swap in a freshly rendered glyph, but only when the shown text
        changes (oMLX signature-gated repaint) — re-rasterizing every tick
        would burn CPU for identical pixels."""
        signature = (format_tps(prefill), format_tps(decode))
        if signature == self._glyph_signature:
            return
        self._glyph_signature = signature
        # rumps' icon setter only accepts file paths, so push the NSImage
        # straight into the shared app dict and let setStatusBarIcon() apply it.
        self._nsapp._app["_icon_nsimage"] = render_glyph(prefill, decode)
        self._nsapp.setStatusBarIcon()
        self.title = None  # image replaces the title text

    # -- launch hooks ---------------------------------------------------------------

    def _post_launch(self, _timer) -> None:
        """Once, after rumps has created the status item."""
        status_item = getattr(self._nsapp, "nsstatusitem", None)
        if status_item is None:
            return
        self._setup_timer.stop()  # fire once
        self._drain_timer.start()

        # Menu-bar-only app: no Dock icon (LSUIElement equivalent, needed
        # because we run unbundled from Python).
        from AppKit import NSApp

        NSApp.setActivationPolicy_(1)  # NSApplicationActivationPolicyAccessory

        # Detach the menu so the button's action fires on click (oMLX-style);
        # the menu is re-shown manually on right click.
        status_item.setMenu_(None)
        button = status_item.button()
        self._click_target = _ClickTarget.alloc().initWithOuter_(self)
        button.setTarget_(self._click_target)
        button.setAction_("click:")
        self._status_item = status_item

        # Render the initial "– / –" glyph right away so we never show the
        # app-name fallback or an empty slot before the first tick.
        self._set_glyph(None, None)

    def _show_menu(self) -> None:
        event = NSApp.currentEvent()
        menu = self.menu._menu  # the underlying NSMenu
        button = self._status_item.button()
        menu.popUpContextMenu_withEvent_forView_(menu, event, button)

    def _toggle_panel(self) -> None:
        extra = "" if self.server_up else f"server unreachable on :{self.port}"
        self.panel.toggle(self.tracker.last, self.tracker, extra)


def main() -> None:
    app = SplashWidgetApp()
    app.run()


if __name__ == "__main__":
    main()