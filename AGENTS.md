# splash-widget — OpenCode guide

Detailed observations and historical research: [docs/discoveries.md](docs/discoveries.md).

## Scope and data flow

- macOS-only Python 3.12 app using `rumps`/PyObjC. It is a **read-only observer** for Splash, oMLX, and Strata; never start, stop, restart, or configure a provider server.
- Entry point: `splash_widget/__main__.py`. Each provider has an adapter and independent daemon poller. Workers retain only the newest snapshot per provider; `_drain` applies updates on the main run loop, then updates histories and repaints the glyph/panel. Keep AppKit work off worker threads.
- Main boundaries: adapters/HTTP in `provider_client.py`, Splash parsing in `client.py`, shared models/URLs in `providers.py`, rates in `rates.py`, and UI in `glyph.py`, `panel.py`, and `panel_views.py`.

## Commands

```bash
uv venv --python 3.12
uv pip install -e .
.venv/bin/python -m unittest discover tests
.venv/bin/python -m unittest tests.test_metrics.RateTrackerTests.test_idle_zero_delta_shows_zero_not_stale_batch
.venv/bin/python -m splash_widget
```

Tests use plain `unittest`; no GUI or external provider is needed. HTTP tests use loopback servers only. Real AppKit rendering still needs user-led visual verification.

## Behavior to preserve

- Splash live rates come from deltas of cumulative prefill/decode token and wall-time counters, not the lifetime `metrics.*_tokens_per_second` gauges. Known idle/inactive phases produce `0`; missing or failed data produces unknown (`–`). Never use stale `current_*_batch` values for normal idle.
- oMLX sums nonnegative live speeds across models/requests. Strata displays its reported `rates.prefill_tok_s` and `rates.answer_tok_s`; do not invent cross-engine aggregates.
- Keep online, busy, and authentication-required states distinct. Histories are per provider, and a non-`None` instance change clears that provider's history.

## Configuration and transport

- **Config…** opens `~/Library/Application Support/splash-widget/config.env`. Direct values and `${ENV_VAR_NAME}` references are supported; API keys are never written to `NSUserDefaults` or logs.
- URL overrides are `SPLASH_WIDGET_SPLASH_URL`, `SPLASH_WIDGET_OMLX_URL`, and `SPLASH_WIDGET_STRATA_URL`. Persisted URL keys are `splashWidgetSplashURL`, `splashWidgetOMLXURL`, and `splashWidgetStrataURL`.
- Strata endpoint joining: a standard root gets `/v1/telemetry`; a base already ending in `/v1` gets `/telemetry`. Redirects are refused, JSON responses are capped at 2 MiB, and API keys must never be sent over remote plain HTTP (use HTTPS or a local SSH tunnel).
- Splash discovery probes each `serve-<port>.json` candidate's `/status` with a 0.5 s timeout, newest record first, and falls back to port `8002`; a runtime record or `phase: "ready"` alone is not proof of liveness.

## PyObjC/AppKit constraints

- The stats panel is intentionally a borderless `NSWindow`, not an `NSPopover`. The drawn X calls `StatsPanel.close()` through `CloseButtonView.mouseDown_`; outside clicks and repeated Stats activation leave a visible panel open, and Stats can reopen it after closing.
- Start `rumps.Timer` on the driving run loop: the setup timer starts in `run()`, and the drain timer starts in `_post_launch()`; do not start timers in `__init__`.
- In `drawRect_`, draw within `self.bounds()` rather than trusting the supplied dirty-region rectangle. View subclasses use selector-shaped methods and `objc.super(Class, self)`, not plain `super()`.
- Borderless-window animation uses the retained timer-driven `_tween`, not `NSWindow.animator()`. The status-bar frame can be degenerate, so horizontal anchoring comes from the non-intercepting click monitor and vertical placement from screen/status-bar geometry.
- To replace the glyph, push an `NSImage` through `self._nsapp._app["_icon_nsimage"]` and call `self._nsapp.setStatusBarIcon()`; the status item is `self._nsapp.nsstatusitem`. The rumps `icon` setter only accepts file paths.

## Packaging

The PyInstaller `.app` bundle and launch-at-login remain planned (M4 in `PLAN.md`); no bundle build is implemented.
