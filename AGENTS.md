# AGENTS.md

Guidance for coding agents working on **splash-widget**.

## Project Overview

A minimal macOS menu-bar widget that shows **live prefill and decode throughput
(tokens/sec)** for the [Splash](https://github.com/incoai/splash) inference
engine, styled after the oMLX menu-bar app. It is a pure **observer**: it reads
Splash's local `/status` API and never starts, stops, or controls the server.

- **Language/runtime:** Python 3.12, macOS only (AppKit via PyObjC).
- **GUI framework:** [`rumps`](https://github.com/jaredschoen/rumps) 0.4.0
  (thin PyObjC wrapper over `NSStatusItem`). No SwiftUI.
- **Interaction model:**
  - **Menu bar:** fixed-size two-line glyph `P: 737tk/s` / `T: 172tk/s`
    (bold numbers, template image — width never jitters).
  - **Left-click:** animated stats panel (borderless `NSWindow`, oMLX-style:
    translucent rounded rect, dot+label rows with aligned value columns,
    two sparklines). Closes on outside click or second click.
  - **Right-click:** settings menu (server, refresh interval, port, quit).
- Splash's own desktop app lacks a prefill/decode readout, which is why this
  standalone widget exists.

## Architecture

```
splash_widget/
├── __main__.py    # rumps App: glyph title, menus, click target, timer wiring
├── poller.py      # background thread: GET /status every N s, backoff when down
├── client.py      # dataclass DTO + parse_status() for the /status JSON subset
├── rates.py       # windowed tok/s from cumulative counter deltas + ring buffer
├── discovery.py   # find the live server port (probes; records can be stale)
├── glyph.py       # menu-bar glyph: format_tps + render_glyph (NSImage raster)
├── panel.py       # stats panel: borderless NSWindow + tween/anchor lifecycle
└── panel_views.py # panel views: PanelView/SparklineView/DotView + build_panel
tests/
├── test_metrics.py     # unit tests for client/rates/glyph (no GUI, no server)
├── test_settings.py    # unit tests for NSUserDefaults value validation (pure)
└── test_main_helpers.py # unit tests for _drain/_set_glyph transitions (stubs)
```

**Data flow:** `poller` (worker thread) fetches `/status` → newest result is
queued → `_drain` (main thread, `rumps.Timer`) → `rates.update()` computes
windowed tok/s → glyph re-rendered (signature-gated) and panel data refreshed.
The click handler captures `NSEvent.mouseLocation()` as the panel anchor.

**Metric semantics (important):**
- Splash's `metrics.*_tokens_per_second` gauges are **lifetime averages since
  engine start** and lag badly. The widget computes a **windowed rate** by
  delta-ing cumulative counters (`prefill_input_tokens`/`prefill_wall_ms`,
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
`splashWidgetPort` / `splashWidgetInterval`; clear the port key to force
rediscovery:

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

Plain `unittest`; covers `client`, `rates`, `glyph` — **no GUI, no server**.

```bash
.venv/bin/python -m unittest discover tests
.venv/bin/python -m unittest tests.test_metrics.RateTrackerTests          # one class
.venv/bin/python -m unittest tests.test_metrics.RateTrackerTests.test_idle_zero_delta_shows_zero_not_stale_batch
```

All tests must pass before committing. Add/update tests when changing
`rates.py`, `client.py`, or `glyph.py`. The PyObjC layers (`panel.py`,
`panel_views.py`, timer/click wiring in `__main__.py`) are not unit-tested —
verify by running; the pure settings validation (`valid_port`/`valid_interval`)
is covered by `tests/test_settings.py`.

## Code Style

- Standard library only beyond `rumps`/PyObjC. HTTP uses `urllib`.
- Defensive parsing: server may omit fields; `_num()` returns `None` for
  missing/invalid values.
- PyObjC view classes expose only selector-shaped methods (trailing
  underscore) or no-arg overrides; layout/build logic lives in plain module
  functions. Use `objc.super(Class, self)`, never `super()`.

### PyObjC traps already paid for (do not rediscover)

This PyObjC 13.1 / macOS build is missing or behaves differently from the
docs in ways that cost hours. Known-bad APIs and their workarounds:

| Trap | Workaround |
|---|---|
| `NSPopover.showRelativeToRect_` silently no-ops (unbundled process); no `initWithContentViewController_behavior_`, no `contentView` | Use a borderless transparent `NSWindow` (`panel.py`) |
| ObjC actions on a plain Python target are **silently dropped** | Action targets must subclass `NSObject` (`_ClickTarget`) |
| `drawRect_`'s `rect` is the dirty region in the **parent's** coords | Always draw within `self.bounds()` |
| A Python exception inside `drawRect_` becomes an ObjC exception during CATransaction flush → SIGTRAP crash | Guard/verify drawing code; crash reports show `NSApplication _crashOnException_` |
| `NSTextFieldCell` alignment depends on parent flip: **top-aligned in flipped views**, bottom-aligned otherwise | Dot/label alignment computed from font metrics for the flipped case (`ascender − capHeight/2` below frame top) |
| `CAShapeLayer` mask over `NSVisualEffectView` traps during layer rendering | Plain `NSBezierPath` fill in `drawRect_` instead |
| `NSWindow.animator()` doesn't animate borderless windows | Frame-by-frame tween via `rumps.Timer` (`_tween`) |
| Status-bar window frame is degenerate (height 0); `convertRectToScreen_` returns garbage | Anchor panels with `NSEvent.mouseLocation()` captured in the click handler |
| `rumps.Timer` only fires after `.start()` **on the driving run loop** | Start timers from overridden `run()`, not `__init__` |
| `rumps` MenuItem submenus are lazy; `.clear()` on childless item crashes | Guard `getattr(item, "_menu", None)` |
| rumps `icon` setter takes file paths only | Push NSImage via `self._nsapp._app["_icon_nsimage"]` + `setStatusBarIcon()` |
| Status item lives on `self._nsapp.nsstatusitem`, not the App | — |

**Missing APIs** (use the noted alternative): `NSFont.monospacedDigitSystemFontOfSize_`
(derive mono via font descriptor symbolic traits, `glyph._mono_font`),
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
(`SMAppService`). See `PLAN.md`. M0–M3 are done; **M4 not started** — do not
document `pyinstaller` commands until the bundle actually builds.

## Pull Request / Commit Guidelines

- Single-purpose commits, imperative subject (e.g. `fix: idle shows 0, not the
  stale last-batch rate`).
- Run the test suite before committing; there is no CI — the local run is the
  gate.

## Additional Notes

- `PLAN.md` holds the design and milestones — read it first.
- Non-goals for v1: controlling the Splash server, multi-server monitoring,
  Prometheus, SSE/push metrics.