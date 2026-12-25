"""splash-widget entry point: multi-provider menu-bar P/T readout.

Run:  .venv/bin/python -m splash_widget

Interaction:
  click       -> rumps status-item menu (Stats, Config, Quit)
  Stats…      -> provider graph/panel
"""

from __future__ import annotations

import os
import subprocess
import threading

import rumps
from AppKit import NSApp

from .config import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_CONFIG_TEXT,
    ConfigWatcher,
    ensure_config_file,
    file_signature,
    read_env_file,
    resolve_env_reference,
)
from .discovery import discover_ports
from .glyph import provider_glyph_signature, render_provider_glyph
from .panel import StatsPanel
from .provider_client import OMLXAdapter, SplashAdapter, StrataAdapter
from .provider_poller import ProviderPoller
from .providers import (
    PROVIDER_LABELS,
    PROVIDER_ORDER,
    ProviderConfig,
    ProviderSnapshot,
    ProviderTracker,
    valid_provider_url,
)

INTERVALS = [0.5, 1.0, 2.0, 3.0]
DEFAULT_INTERVAL = 1.0
DRAIN_INTERVAL = 0.15  # main-thread UI refresh from the poller queues
DEFAULT_OMLX_URL = "http://127.0.0.1:8000"
DEFAULT_STRATA_URL = "http://127.0.0.1:8080"
_URL_DEFAULTS_KEYS = {
    "splash": "splashWidgetSplashURL",
    "omlx": "splashWidgetOMLXURL",
    "strata": "splashWidgetStrataURL",
}
_URL_MENU_KEYS = {
    "splash": "Splash URL",
    "omlx": "oMLX URL",
    "strata": "Strata URL",
}
_URL_ENV = {
    "splash": "SPLASH_WIDGET_SPLASH_URL",
    "omlx": "SPLASH_WIDGET_OMLX_URL",
    "strata": "SPLASH_WIDGET_STRATA_URL",
}
_KEY_ENV = {
    "splash": ("SPLASH_WIDGET_SPLASH_API_KEY", "SPLASH_API_KEY"),
    "omlx": ("SPLASH_WIDGET_OMLX_API_KEY", "OMLX_API_KEY"),
    "strata": (
        "SPLASH_WIDGET_STRATA_API_KEY",
        "STRATA_TELEMETRY_KEY",
        "STRATA_API_KEY",
    ),
}
_UNSET = object()
_CONFIG_URL_KEYS = {env: name for name, env in _URL_ENV.items()}
_CONFIG_KEY_KEYS = {
    variable: name
    for name, variables in _KEY_ENV.items()
    for variable in variables
}
_CONFIG_REFRESH_KEYS = {"SPLASH_WIDGET_REFRESH_INTERVAL", "SPLASH_WIDGET_INTERVAL"}
_CONFIG_ALLOWED_KEYS = (
    set(_CONFIG_URL_KEYS) | set(_CONFIG_KEY_KEYS) | _CONFIG_REFRESH_KEYS
)


def valid_port(stored) -> bool:
    """True if a value persisted in NSUserDefaults is a usable port."""
    return isinstance(stored, int) and 0 < stored <= 65535


def valid_interval(stored) -> bool:
    """True if a value persisted in NSUserDefaults is a known interval."""
    return isinstance(stored, float) and stored in INTERVALS


class SplashWidgetApp(rumps.App):
    def __init__(self) -> None:
        super().__init__("Splash", title="–", quit_button=None)
        self.config_path = DEFAULT_CONFIG_PATH
        self._file_env = {}
        self._config_signature = None
        try:
            ensure_config_file(self.config_path, DEFAULT_CONFIG_TEXT)
            self._file_env = read_env_file(self.config_path, _CONFIG_ALLOWED_KEYS)
            self._config_signature = file_signature(self.config_path)
        except (OSError, UnicodeError):
            pass
        self._config_watcher = None
        try:
            self._config_watcher = ConfigWatcher(self.config_path)
            self._config_watcher.start()
        except (OSError, AttributeError):
            # Keep the old signature check as a fallback on unsupported systems.
            self._config_watcher = None
        self.port: int = self._load_port()
        self.interval: float = self._load_interval()
        self.panel = StatsPanel(self)

        self.adapters = {
            "splash": SplashAdapter(),
            "omlx": OMLXAdapter(),
            "strata": StrataAdapter(),
        }
        self.provider_urls = {
            name: self._load_provider_url(name) for name in PROVIDER_ORDER
        }
        self.api_keys = {name: self._load_api_key(name) for name in PROVIDER_ORDER}
        self.providers = {
            name: self._make_config(name) for name in PROVIDER_ORDER
        }
        self.provider_trackers = {
            name: ProviderTracker(name) for name in PROVIDER_ORDER
        }
        self.provider_states = {
            name: self.provider_trackers[name].snapshot
            for name in PROVIDER_ORDER
        }

        self._provider_pending: dict = {}
        self._pending_lock = threading.Lock()
        self._provider_glyph_signature = None

        self.build_menu()
        self.pollers = {
            name: ProviderPoller(
                name,
                self.adapters[name],
                lambda name=name: self.providers[name],
                lambda snapshot, name=name: self._on_provider_tick(name, snapshot),
                self.interval,
            )
            for name in PROVIDER_ORDER
        }
        for poller in self.pollers.values():
            poller.start()

        # Timers only fire once .start() is called, and a Timer's NSTimer is
        # bound to the run loop that calls start(). Start both in run().
        self._setup_timer = rumps.Timer(self._post_launch, 0.05)
        self._drain_timer = rumps.Timer(self._drain, DRAIN_INTERVAL)

    def run(self, **options):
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
        for variable in ("SPLASH_WIDGET_REFRESH_INTERVAL", "SPLASH_WIDGET_INTERVAL"):
            value = os.environ.get(variable)
            if value:
                try:
                    interval = float(value)
                except ValueError:
                    continue
                if valid_interval(interval):
                    return interval
        file_value = getattr(self, "_file_env", {}).get(
            "SPLASH_WIDGET_REFRESH_INTERVAL"
        )
        if file_value is None:
            file_value = getattr(self, "_file_env", {}).get("SPLASH_WIDGET_INTERVAL")
        if file_value:
            try:
                interval = float(file_value)
            except ValueError:
                interval = None
            if interval is not None and valid_interval(interval):
                return interval
        stored = self._defaults.objectForKey_("splashWidgetInterval")
        if valid_interval(stored):
            return stored
        return DEFAULT_INTERVAL

    def _load_provider_url(self, name: str) -> str:
        if name == "splash":
            default = f"http://127.0.0.1:{self.port}"
        elif name == "omlx":
            default = DEFAULT_OMLX_URL
        else:
            default = DEFAULT_STRATA_URL
        env_url = os.environ.get(_URL_ENV[name])
        if env_url and valid_provider_url(env_url, name):
            return env_url
        file_url = getattr(self, "_file_env", {}).get(_URL_ENV[name])
        if file_url:
            file_url = resolve_env_reference(file_url)
            if file_url and valid_provider_url(file_url, name):
                return file_url
        stored = self._defaults.objectForKey_(_URL_DEFAULTS_KEYS[name])
        if valid_provider_url(stored, name):
            return stored
        return default

    def _load_api_key(self, name: str):
        for variable in _KEY_ENV[name]:
            value = os.environ.get(variable)
            if value:
                return value
        file_env = getattr(self, "_file_env", {})
        for variable in _KEY_ENV[name]:
            value = file_env.get(variable)
            if value is None:
                continue
            resolved = resolve_env_reference(value)
            if resolved:
                return resolved
        return None

    def _make_config(self, name: str) -> ProviderConfig:
        return ProviderConfig(
            provider=name,
            url=self.provider_urls[name],
            api_key=self.api_keys[name],
        )

    def _save(self, key: str, value) -> None:
        self._defaults.setObject_forKey_(value, key)
        self._defaults.synchronize()

    def _replace_provider(self, name: str, *, url=_UNSET, key=_UNSET) -> None:
        if url is not _UNSET:
            self.provider_urls[name] = url
            self._save(_URL_DEFAULTS_KEYS[name], url)
        if key is not _UNSET:
            self.api_keys[name] = key or None
        self.providers[name] = self._make_config(name)
        self.adapters[name].reset()
        self.provider_trackers[name].reset()
        self.provider_states[name] = self.provider_trackers[name].snapshot

    # -- menu ------------------------------------------------------------------

    def build_menu(self) -> None:
        self.menu = [
            rumps.MenuItem(_URL_MENU_KEYS["splash"], callback=self._noop),
            rumps.MenuItem(_URL_MENU_KEYS["omlx"], callback=self._noop),
            rumps.MenuItem(_URL_MENU_KEYS["strata"], callback=self._noop),
            None,
            rumps.MenuItem("Stats…", callback=self._show_stats),
            rumps.MenuItem("Config…", callback=self._open_config),
            None,
            rumps.MenuItem("Quit", callback=self._quit),
        ]
        self._sync_server_label()

    def _reload_config(self, force: bool = False) -> None:
        path = getattr(self, "config_path", None)
        if path is None:
            return
        try:
            signature = file_signature(path)
            values = read_env_file(path, _CONFIG_ALLOWED_KEYS)
        except (OSError, UnicodeError):
            return
        if not force and signature == self._config_signature:
            return
        self._file_env = values
        self._config_signature = signature
        self._apply_file_config(values)

    def _apply_file_config(self, values: dict) -> None:
        for name, env in _URL_ENV.items():
            value = values.get(env)
            if value is None:
                continue
            value = resolve_env_reference(value)
            if (
                value
                and valid_provider_url(value, name)
                and value != self.provider_urls[name]
            ):
                self._replace_provider(name, url=value)

        for name, variables in _KEY_ENV.items():
            value = None
            found = False
            for variable in variables:
                if variable in values:
                    value = values[variable]
                    found = True
                    break
            if not found:
                continue
            if value == "":
                resolved = None
            else:
                resolved = resolve_env_reference(value)
                if resolved is None:
                    continue
            if resolved != self.api_keys[name]:
                self._replace_provider(name, key=resolved)

        interval_value = values.get("SPLASH_WIDGET_REFRESH_INTERVAL")
        if interval_value is None:
            interval_value = values.get("SPLASH_WIDGET_INTERVAL")
        if interval_value is not None:
            try:
                interval = float(interval_value)
            except ValueError:
                interval = None
            if (
                interval is not None
                and valid_interval(interval)
                and interval != self.interval
            ):
                self.interval = interval
                for poller in self.pollers.values():
                    poller.interval = interval
                self._save("splashWidgetInterval", interval)
        self._sync_server_label()

    def _open_config(self, _sender) -> None:
        self._reload_config(force=True)
        commands = (
            ["open", "-a", "TextEdit", str(self.config_path)],
            ["open", str(self.config_path)],
        )
        for command in commands:
            try:
                result = subprocess.run(
                    command,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
                if result.returncode == 0:
                    return
            except (OSError, subprocess.SubprocessError):
                continue
        rumps.alert(
            f"Could not open configuration file: {self.config_path}", ok="OK"
        )

    @staticmethod
    def _noop(_sender) -> None:
        pass

    def _sync_server_label(self) -> None:
        for name in PROVIDER_ORDER:
            self.menu[_URL_MENU_KEYS[name]].title = (
                f"{PROVIDER_LABELS[name]}: {self.provider_urls[name]}"
            )

    def _quit(self, _sender) -> None:
        self.panel.close()
        watcher = getattr(self, "_config_watcher", None)
        if watcher is not None:
            watcher.stop()
            watcher.join()
        for poller in self.pollers.values():
            poller.stop()
            poller.join()
        rumps.quit_application()

    # -- polling -----------------------------------------------------------------

    def _on_provider_tick(self, name: str, snapshot: ProviderSnapshot) -> None:
        """Worker-thread callback; retain only the newest snapshot per provider."""
        with self._pending_lock:
            self._provider_pending[name] = snapshot

    def _drain(self, _timer) -> None:
        # Filesystem events trigger config reloads; the fallback retains the
        # old signature check only when kqueue is unavailable.
        watcher = getattr(self, "_config_watcher", None)
        if watcher is None:
            self._reload_config()
        elif watcher.changed.is_set():
            watcher.changed.clear()
            self._reload_config(force=True)
        with self._pending_lock:
            updates = dict(self._provider_pending)
            self._provider_pending = {}
        if not updates:
            return
        for name, snapshot in updates.items():
            tracker = self.provider_trackers[name]
            tracker.update(snapshot)
            self.provider_states[name] = tracker.snapshot
        self._set_provider_glyph()
        self.panel.refresh_providers(self.provider_states, self.provider_trackers)

    def _set_provider_glyph(self) -> None:
        """Repaint the three-provider color glyph only when pixels may change."""
        try:
            appearance = NSApp.effectiveAppearance().name
        except Exception:
            appearance = None
        signature = (provider_glyph_signature(self.provider_states), appearance)
        if signature == self._provider_glyph_signature:
            return
        self._provider_glyph_signature = signature
        self._nsapp._app["_icon_nsimage"] = render_provider_glyph(self.provider_states)
        self._nsapp.setStatusBarIcon()
        self.title = None

    # -- launch hooks ---------------------------------------------------------------

    def _post_launch(self, _timer) -> None:
        status_item = getattr(self._nsapp, "nsstatusitem", None)
        if status_item is None:
            return
        self._setup_timer.stop()
        self._drain_timer.start()

        try:
            self.panel.track_status_item(status_item)
        except Exception:
            self.panel.status_window = None

        self._set_provider_glyph()

    def _show_stats(self, _sender) -> None:
        self._toggle_panel()

    def _toggle_panel(self) -> None:
        self.panel.toggle(
            provider_states=self.provider_states,
            provider_trackers=self.provider_trackers,
        )


def main() -> None:
    app = SplashWidgetApp()
    app.run()


if __name__ == "__main__":
    main()
