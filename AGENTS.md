# AGENTS.md

Guidance for coding agents working on **splash-widget**.

## Project Overview

A minimal macOS menu-bar widget that shows **live prefill and decode throughput
(tokens/sec)** for **Splash, oMLX, and Strata**, styled after the oMLX menu-bar
app. It is a pure **observer**: it reads provider status/telemetry APIs and
never starts, stops, or controls a server.

- **Language/runtime:** Python 3.12, macOS only (AppKit via PyObjC).
- **GUI framework:** [`rumps`](https://github.com/jaredschoen/rumps) 0.4.0
  (thin PyObjC wrapper over `NSStatusItem`). No SwiftUI.
- **Interaction model:**
  - **Menu bar:** fixed-size 3-column × 2-row compact color glyph (`SP`/`OM`/`ST`,
    `P:`/`T:` rows, values without units in the menu bar, bold values,
    non-template image — width never jitters). Fixed value cells use the
    supported maxima of 4 prefill digits and 3 decode digits (`"9,999"` and
    `"999"` probes); the larger P/T cell is shared to preserve alignment.
    `*` busy, `?` busy unknown, `-` offline, `!` auth required.
  - **Click:** rumps status-item menu with read-only **Splash**, **oMLX**, and
    **Strata** URL rows, plus **Stats…**, **Config…**, and **Quit**. The URL
    rows refresh when the configuration file changes.
  - **Stats…:** animated stats panel (borderless `NSWindow`, oMLX-style:
    translucent rounded rect, per-provider status, dot+label rows with aligned
    value columns, independent sparklines). Stays open until the drawn X
    control is clicked; outside clicks and repeated Stats activation do not
    close it, and Stats can reopen it after closing.
  - **Config…:** opens `~/Library/Application Support/splash-widget/config.env`
    in TextEdit; saved changes reload automatically.
- Splash's own desktop app lacks a prefill/decode readout, which is why this
  standalone widget exists.

## Architecture

```
splash_widget/
├── __main__.py    # rumps App: provider drain, Config/Stats/Quit menus, timers
├── config.py      # private user-editable .env file, kqueue watcher, reference resolution
├── providers.py   # provider DTOs, shared parsing/metadata, URL validation, histories
├── provider_client.py # read-only HTTP + provider adapters
├── provider_poller.py # independent per-provider worker/backoff
├── client.py      # dataclass DTO + parse_status() for the /status JSON subset
├── rates.py       # windowed tok/s from cumulative counter deltas + ring buffer
├── discovery.py   # find the live server port (probes; records can be stale)
├── glyph.py       # fixed 3×2 color menu-bar glyph + formatting
├── panel.py       # stats panel: borderless NSWindow + tween/anchor lifecycle
└── panel_views.py # provider columns, labels, dots, and sparklines
tests/
├── test_metrics.py     # unit tests for client/rates/glyph (no GUI, no server)
├── test_config.py      # config parsing/reload/settings tests
├── test_discovery.py   # port-record parsing and live-probe tests
├── test_settings.py    # unit tests for NSUserDefaults value validation (pure)
├── test_providers.py   # provider parsers/URLs/histories/glyph pure logic
├── test_provider_poller.py # independent worker/thread tests
├── test_http.py        # local-only HTTP redirect/auth/size/Strata tests
├── test_multi_main.py  # multi-provider drain/signature tests (stubs)
└── test_panel_lifecycle.py # panel lifecycle tests (fakes)
```

**Data flow:** each provider worker fetches its adapter → newest result is
queued per provider → `_drain` (main thread, `rumps.Timer`) → provider tracker
updates independent history → glyph/panel re-rendered (signature-gated).
The **Stats…** menu item opens the panel; its horizontal anchor is recorded
from the status-item click by the existing non-intercepting mouse monitor,
and its vertical position uses the screen and status-bar thickness.

**Metric semantics (important):**
- Splash's `metrics.*_tokens_per_second` gauges are **lifetime averages since
  engine start** and lag badly. They are not retained for display; the widget
  computes a **windowed rate** by delta-ing cumulative counters
  (`prefill_input_tokens`/`prefill_wall_ms`,
  `decode_output_tokens`/`decode_wall_ms`) between polls. See `rates.py`.
- **Idle vs unknown:** zero counter delta = idle → `0`; failed fetch/missing
  data = unknown → `–`. The distinction lives in `format_tps(None)` and the
  glyph signature gate, not in a `Rates` accessor.
- The `current_*_batch` fallback applies only on the first tick or after a
  counter reset — never for the normal idle case (that bug showed stale rates).
- Sparkline history rolls `0` on unknown ticks so timelines stay contiguous.

## Setup Commands

Uses [`uv`](https://github.com/astral-sh/uv). A `.venv` already exists.

```bash
uv venv --python 3.12
uv pip install -e .          # installs rumps + the package (editable)
```

## Development Workflow

```bash
.venv/bin/python -m splash_widget                              # foreground
nohup .venv/bin/python -m splash_widget > /tmp/splash-widget.log 2>&1 &   # background
pkill -f splash_widget                                         # stop
```

No build step during development. Settings persist in `NSUserDefaults` under
provider URL keys (`splashWidgetSplashURL` / `splashWidgetOMLXURL` /
`splashWidgetStrataURL`), `splashWidgetPort` / `splashWidgetInterval`; clear a
URL key to force the default. **Config…** opens the private user-managed file
`~/Library/Application Support/splash-widget/config.env` in TextEdit and
reloads saved changes. A kqueue filesystem watcher signals the UI drain when
the file changes; **Config…** also forces an immediate reload. If kqueue is
unavailable, the previous 0.15 s signature check remains as a fallback.
Provider network polling is independent of config reloads. API keys are
environment references or in-memory values, never defaults or logs. Optional
URL environment overrides are `SPLASH_WIDGET_*_URL`.

```bash
.venv/bin/python -c "from Foundation import NSUserDefaults; d=NSUserDefaults.standardUserDefaults(); d.removeObjectForKey_('splashWidgetPort'); d.synchronize()"
```

**Visual verification requires the user.** The agent has no screen-recording
permission (`screencapture` fails) and macOS blocks reading
`…/TemporaryItems/NSIRD_screencaptureui_*/` screenshots. For any UI change:
run the app, ask the user to click and screenshot, and calibrate from their
feedback. Offscreen render measurements are unreliable for subview layout
(see flipped-view notes below).

## Testing Instructions

Plain `unittest`; covers providers, local HTTP, rates, glyph, polling, and
app drain transitions — **no GUI or external server needed**.

```bash
.venv/bin/python -m unittest discover tests
.venv/bin/python -m unittest tests.test_metrics.RateTrackerTests          # one class
.venv/bin/python -m unittest tests.test_metrics.RateTrackerTests.test_idle_zero_delta_shows_zero_not_stale_batch
```

All tests must pass before committing. Add/update tests when changing
`rates.py`, `client.py`, or `glyph.py`. The PyObjC AppKit integration (`panel.py`, `panel_views.py`, timer/click
wiring in `__main__.py`) still needs visual verification; the pure settings
validation (`valid_port`/`valid_interval`), anchor handling, and close lifecycle
are covered by `tests/test_panel_lifecycle.py`.

## Code Style

- Standard library only beyond `rumps`/PyObjC. HTTP uses `urllib`.
- Defensive parsing: server may omit fields; shared `parse_number()` in
  `providers.py` returns `None` for missing/invalid values.
- PyObjC view classes expose only selector-shaped methods (trailing
  underscore) or no-arg overrides; layout/build logic lives in plain module
  functions. Use `objc.super(Class, self)`, never `super()`.

### PyObjC traps already paid for (do not rediscover)

This PyObjC 13.1 / macOS build is missing or behaves differently from the
docs in ways that cost hours. Known-bad APIs and their workarounds:

| Trap | Workaround |
|---|---|
| `NSPopover.showRelativeToRect_` silently no-ops (unbundled process); no `initWithContentViewController_behavior_`, no `contentView` | Use a borderless transparent `NSWindow` (`panel.py`) |
| Plain Python ObjC action targets were silently dropped in the earlier native-button approach | Current panel close uses `CloseButtonView.mouseDown_` → `StatsPanel.close()`; do not reintroduce that target/action path |
| `drawRect_`'s `rect` is the dirty region in the **parent's** coords | Always draw within `self.bounds()` |
| A Python exception inside `drawRect_` becomes an ObjC exception during CATransaction flush → SIGTRAP crash | Guard/verify drawing code; crash reports show `NSApplication _crashOnException_` |
| `NSTextFieldCell` alignment depends on parent flip: **top-aligned in flipped views**, bottom-aligned otherwise | Dot/label alignment computed from font metrics for the flipped case (`ascender − capHeight/2` below frame top) |
| `CAShapeLayer` mask over `NSVisualEffectView` traps during layer rendering | Plain `NSBezierPath` fill in `drawRect_` instead |
| `NSWindow.animator()` doesn't animate borderless windows | Frame-by-frame tween via `rumps.Timer` (`_tween`) |
| Status-bar window frame is degenerate (height 0); `convertRectToScreen_` returns garbage | Record the status-item click x with the existing non-intercepting mouse monitor; use screen/status-bar geometry for vertical placement |
| `rumps.Timer` only fires after `.start()` **on the driving run loop** | Start timers from overridden `run()`, not `__init__` |
| `rumps` MenuItem submenus are lazy; `.clear()` on childless item crashes | Guard `getattr(item, "_menu", None)` |
| rumps `icon` setter takes file paths only | Push NSImage via `self._nsapp._app["_icon_nsimage"]` + `setStatusBarIcon()` |
| Status item lives on `self._nsapp.nsstatusitem`, not the App | — |

**Missing APIs** (use the noted alternative): `NSFont.monospacedDigitSystemFontOfSize_`
(derive mono via font descriptor symbolic traits, `glyph.mono_font`),
`NSTextField.labelWithString_…` (plain `initWithFrame_` + setters),
`CGRect.inset` (compute manually), `NSBezierPath.closeSubpath` (use
`closePath`), `NSWindow.setFrame_display_screen_` / `.notifications()` (use
`setFrame_display_` / `NSNotificationCenter.defaultCenter()`),
`CGPathCreateWithRoundedRect` CGRect args won't depythonify (build with
`NSBezierPath` and call `.CGPath()`), `NSColorAttributeName` (it's
`NSForegroundColorAttributeName`, in AppKit not Foundation).

## Key Runtime Facts

- **Server discovery (`discovery.py`):** Splash leaves stale `serve-<port>.json`
  records when a server crashes. Discovery **probes each candidate's `/status`**
  (0.5 s timeout), keeps only live ports, orders by record mtime, falls back to
  `8002`. Never trust `phase: "ready"` alone.
- **`/status` is public** on a default Splash install; the API key only guards
  inference endpoints. The widget never needs it.
- The app sets `NSApplicationActivationPolicyAccessory` at launch (no Dock
  icon; runs unbundled).
- `/status` shapes were verified against splash 1.8.0 during development
  (see `docs/api.md` in the incoai/splash repo for the documented contract;
  `current_*_batch` fields are emitted but undocumented there).

## Build and Deployment (planned — M4, not implemented)

Target: PyInstaller `.app` bundle with `LSUIElement` + optional launch-at-login
(`SMAppService`). See `PLAN.md`. M0–M3 and M5 are implemented; **M4 not started** — do not
document `pyinstaller` commands until the bundle actually builds.

## Pull Request / Commit Guidelines

- Single-purpose commits, imperative subject (e.g. `fix: idle shows 0, not the
  stale last-batch rate`).
- Run the test suite before committing; there is no CI — the local run is the
  gate.

## Additional Notes

- `PLAN.md` holds the design and milestones — read it first.
- Non-goals for v1: controlling any provider server, Prometheus ingestion,
  nested oMLX→Splash attribution, SSE/push metrics.