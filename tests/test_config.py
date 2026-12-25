"""Tests for the user-editable Config… environment file."""

import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import rumps

from splash_widget.__main__ import SplashWidgetApp
from splash_widget.config import (
    DEFAULT_CONFIG_TEXT,
    ConfigWatcher,
    ensure_config_file,
    parse_env,
    read_env_file,
    resolve_env_reference,
)

ALLOWED = {
    "SPLASH_WIDGET_SPLASH_URL",
    "SPLASH_WIDGET_OMLX_URL",
    "SPLASH_WIDGET_STRATA_URL",
    "SPLASH_WIDGET_OMLX_API_KEY",
    "SPLASH_WIDGET_REFRESH_INTERVAL",
}


class EnvFileTests(unittest.TestCase):
    def test_default_config_has_one_key_variable_per_provider(self):
        for variable in (
            "SPLASH_WIDGET_SPLASH_API_KEY",
            "SPLASH_WIDGET_OMLX_API_KEY",
            "SPLASH_WIDGET_STRATA_API_KEY",
        ):
            self.assertIn(f"# {variable}=", DEFAULT_CONFIG_TEXT)

    def test_parse_env_ignores_comments_and_unrelated_variables(self):
        values = parse_env(
            "# comment\n"
            "SPLASH_WIDGET_SPLASH_URL=http://127.0.0.1:8002\n"
            "OTHER_SETTING=ignored\n"
            "export SPLASH_WIDGET_OMLX_API_KEY=${OMLX_API_KEY}\n"
            "SPLASH_WIDGET_REFRESH_INTERVAL=2\n",
            ALLOWED,
        )
        self.assertEqual(values["SPLASH_WIDGET_SPLASH_URL"], "http://127.0.0.1:8002")
        self.assertEqual(values["SPLASH_WIDGET_OMLX_API_KEY"], "${OMLX_API_KEY}")
        self.assertEqual(values["SPLASH_WIDGET_REFRESH_INTERVAL"], "2")
        self.assertNotIn("OTHER_SETTING", values)

    def test_ensure_config_file_preserves_existing_edits_and_is_private(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "config.env"
            ensure_config_file(path, "SPLASH_WIDGET_REFRESH_INTERVAL=1\n")
            self.assertTrue(path.exists())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            path.write_text("SPLASH_WIDGET_REFRESH_INTERVAL=3\n", encoding="utf-8")
            ensure_config_file(path, "SPLASH_WIDGET_REFRESH_INTERVAL=1\n")
            self.assertEqual(
                read_env_file(path, ALLOWED)["SPLASH_WIDGET_REFRESH_INTERVAL"], "3"
            )

    def test_environment_reference_resolution(self):
        self.assertEqual(
            resolve_env_reference("${OMLX_API_KEY}", {"OMLX_API_KEY": "test-value"}),
            "test-value",
        )
        self.assertIsNone(resolve_env_reference("${MISSING}", {}))
        self.assertEqual(resolve_env_reference("direct-value", {}), "direct-value")


class ConfigWatcherTests(unittest.TestCase):
    def test_write_and_rename_signal_config_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.env"
            path.write_text("SPLASH_WIDGET_REFRESH_INTERVAL=1\n", encoding="utf-8")
            watcher = ConfigWatcher(path)
            watcher.start()
            self.addCleanup(lambda: (watcher.stop(), watcher.join()))

            path.write_text("SPLASH_WIDGET_REFRESH_INTERVAL=2\n", encoding="utf-8")
            self.assertTrue(watcher.changed.wait(2.0))
            watcher.changed.clear()

            replacement = Path(directory) / "replacement.env"
            replacement.write_text("SPLASH_WIDGET_REFRESH_INTERVAL=3\n", encoding="utf-8")
            replacement.replace(path)
            self.assertTrue(watcher.changed.wait(2.0))


class ConfigMenuTests(unittest.TestCase):
    def test_menu_has_provider_url_rows_and_config_actions(self):
        base = rumps.App("config-menu-test", quit_button=None)
        app = object.__new__(SplashWidgetApp)
        app._menu = base._menu
        app.provider_urls = {
            "splash": "http://127.0.0.1:8002",
            "omlx": "http://127.0.0.1:8000",
            "strata": "http://127.0.0.1:8080",
        }
        app.build_menu()
        keys = set(app._menu.keys())
        self.assertIn("Config…", keys)
        self.assertIn("Quit", keys)
        self.assertNotIn("Server", keys)
        self.assertEqual(
            app.menu["Splash URL"].title,
            "Splash: http://127.0.0.1:8002",
        )
        self.assertEqual(
            app.menu["oMLX URL"].title,
            "oMLX: http://127.0.0.1:8000",
        )
        self.assertEqual(
            app.menu["Strata URL"].title,
            "Strata: http://127.0.0.1:8080",
        )

    def test_sync_server_label_updates_each_provider_url(self):
        base = rumps.App("config-menu-reload-test", quit_button=None)
        app = object.__new__(SplashWidgetApp)
        app._menu = base._menu
        app.provider_urls = {
            "splash": "http://127.0.0.1:8002",
            "omlx": "http://127.0.0.1:8000",
            "strata": "http://127.0.0.1:8080",
        }
        app.build_menu()
        app.provider_urls["splash"] = "http://127.0.0.1:9002"
        app.provider_urls["omlx"] = "http://127.0.0.1:9000"
        app.provider_urls["strata"] = "http://127.0.0.1:9080"
        app._sync_server_label()
        self.assertEqual(
            app.menu["Splash URL"].title,
            "Splash: http://127.0.0.1:9002",
        )
        self.assertEqual(
            app.menu["oMLX URL"].title,
            "oMLX: http://127.0.0.1:9000",
        )
        self.assertEqual(
            app.menu["Strata URL"].title,
            "Strata: http://127.0.0.1:9080",
        )

    def test_open_config_launches_textedit_without_a_rumps_window(self):
        app = object.__new__(SplashWidgetApp)
        app.config_path = Path("/tmp/splash-widget-test-config.env")
        app._reload_config = mock.Mock()
        with mock.patch(
            "splash_widget.__main__.subprocess.run",
            return_value=mock.Mock(returncode=0),
        ) as run:
            app._open_config(None)
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["open", "-a", "TextEdit"])
        app._reload_config.assert_called_once_with(force=True)

    def test_apply_file_config_updates_providers_and_refresh_without_saving_keys(self):
        app = object.__new__(SplashWidgetApp)
        app.provider_urls = {
            "splash": "http://127.0.0.1:8002",
            "omlx": "http://127.0.0.1:8000",
            "strata": "http://127.0.0.1:8080",
        }
        app.api_keys = {"splash": None, "omlx": None, "strata": None}
        app.interval = 1.0
        app.pollers = {"splash": mock.Mock(interval=1.0)}
        app._replace_provider = mock.Mock()
        app._save = mock.Mock()
        app._sync_server_label = mock.Mock()
        app._apply_file_config({
            "SPLASH_WIDGET_OMLX_URL": "http://127.0.0.1:9000",
            "SPLASH_WIDGET_OMLX_API_KEY": "session-only-test",
            "SPLASH_WIDGET_REFRESH_INTERVAL": "2",
        })
        self.assertEqual(app.interval, 2.0)
        self.assertEqual(app.pollers["splash"].interval, 2.0)
        app._replace_provider.assert_any_call(
            "omlx", url="http://127.0.0.1:9000"
        )
        app._replace_provider.assert_any_call(
            "omlx", key="session-only-test"
        )
        app._save.assert_called_once_with("splashWidgetInterval", 2.0)
        app._sync_server_label.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
