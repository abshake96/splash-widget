# splash-widget — Plan

A minimal macOS menu-bar widget showing **live prefill and decode tok/s** for the
Splash inference engine (like oMLX's menu-bar P/T readout, but standalone).
**Stack: Python + rumps**.

## Architecture

Python 3.12+, rumps + PyObjC. venv in project dir, stdlib `urllib` for HTTP.

```
splash-widget/
├── PLAN.md
├── pyproject.toml             # rumps dependency
├── splash_widget/
│   ├── __init__.py
│   ├── __main__.py            # rumps.App entry: status item, menus, click→panel
│   ├── poller.py              # background thread: GET /status every N s
│   ├── client.py              # urllib + dataclass DTO for /status
│   ├── rates.py               # windowed tok/s from counter deltas + ring buffer
│   ├── discovery.py           # find server port from runtime/serve-*.json
│   ├── glyph.py               # title formatting ("P: 1618 / T: 131", compact k)
│   ├── panel.py               # stats panel: borderless NSWindow + tween/anchor lifecycle
│   └── panel_views.py         # panel views: rounded rect + sparklines (PyObjC)
└── tests/
```

### Metric pipeline
1. Poll `GET http://127.0.0.1:PORT/status` every 1 s (menu-configurable 0.5–3 s).
2. From `metrics` block:
   - **Live decode tok/s**: windowed rate `(decode_output_tokens₂−₁) / Δt` between polls;
     fall back to `current_decode_batch.tokens_per_second` when `valid`.
   - **Live prefill tok/s**: same with `prefill_input_tokens`/`prefill_wall_ms`;
     fallback `current_prefill_batch`.
   - Session averages available directly (`*_tokens_per_second` gauges).
3. RateTracker keeps a 60-sample ring buffer (≈1 min) for sparklines; rolls 0 on
   unknown to keep timelines contiguous (oMLX lesson).
4. Server down / fetch error → "–" (distinct from idle 0), retry with backoff;
   single repaint on success↔failure transition.

### Server discovery
- Scan `~/Library/Application Support/Splash/runtime/serve-*.json` for candidate
  ports, then **probe each port's `/status`** — records go stale when a server
  crashes, so `phase` alone is not trusted. Newest record first.
- Fallback: configured port (default 8002), stored in `NSUserDefaults`.

### UI (as built — see AGENTS.md for the current architecture)
- **Menu-bar glyph**: fixed-size two-line NSImage `P: 737tk/s` / `T: 172tk/s`
  (bold numbers, template image), "–" when server unreachable.
- **Click → stats panel** (borderless NSWindow; NSPopover no-ops here): live +
  avg prefill/decode in aligned columns, two `NSBezierPath` sparklines
  (60 samples), animated open/close, closes on outside click.
- **Menu** (right-click): server, refresh interval, port override, quit.

## Milestones
- **M0 — Scaffold**: venv, package, rumps app with static title. [done]
- **M1 — Metrics live**: poller + client + rates; real P/T numbers on the menu bar.
  **oMLX-parity milestone.** [done]
- **M2 — Robustness**: nil-vs-zero, backoff, server discovery, formatting polish. [done]
- **M3 — Panel**: click-to-expand with sparklines (NSWindow panel, oMLX styling,
  animation, live sync). [done]
- **M4 — Ship**: PyInstaller `.app` bundle (`LSUIElement`), optional launch-at-login. [not started]

## Decisions (locked)
- Stack: Python + rumps. Display: fixed-size glyph image with live windowed rates.
- Stats panel with sparklines: done (M3), as an NSWindow (NSPopover unusable here).
- Launch at login: menu toggle (M4).

## Non-goals (v1)
- Starting/stopping the splash server. Multi-server monitoring. Prometheus.