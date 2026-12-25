# splash-widget

A macOS menu-bar observer for **Splash, oMLX, and Strata** live prefill/decode
throughput (tokens/sec), in the style of oMLX's menu-bar readout.

```
┌──────────────────────────────────────────────┐
│ SP* P: 1,618tk/s  OM  P: 512tk/s  ST- P: –  │
│ SP* T:  131tk/s  OM  T:  43tk/s   ST- T: –  │
└──────────────────────────────────────────────┘
```

- **Click** — rumps status-item menu with read-only **Splash**, **oMLX**, and
  **Strata** URL rows, plus **Stats…**, **Config…**, and **Quit**. URL rows
  refresh when the configuration file changes.
- **Stats…** — animated translucent panel with per-provider online/busy
  status, P/T rows, dots, and independent sparklines, anchored below the
  menu-bar icon. It stays open until the drawn **X** control is clicked;
  outside clicks and repeated Stats activation do not close it, and Stats can
  reopen it after closing.
- **Config…** — opens `~/Library/Application Support/splash-widget/config.env`
  in TextEdit; saved changes are reloaded automatically.
- **Pure observer:** it only performs read-only HTTP requests and never starts,
  stops, restarts, or configures a provider server.

## Requirements

- macOS (Apple Silicon recommended)
- Python 3.12+
- Running providers you want to observe; each URL is configurable.

## Install & run

```bash
git clone https://github.com/abshake96/splash-widget && cd splash-widget
python3.12 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m splash_widget        # or: .venv/bin/splash-widget
```

Splash auto-discovers live runtime records and falls back to port `8002`.
oMLX defaults to `127.0.0.1:8000`; Strata defaults to `127.0.0.1:8080`.
Override any provider through **Config…** or the environment variables below.

Run in the background:

```bash
nohup .venv/bin/python -m splash_widget > /tmp/splash-widget.log 2>&1 &
```

## Configuration and secrets

Environment URL overrides are also supported:

```bash
export SPLASH_WIDGET_SPLASH_URL=http://127.0.0.1:8002
export SPLASH_WIDGET_OMLX_URL=http://127.0.0.1:8000
export SPLASH_WIDGET_STRATA_URL=http://127.0.0.1:8080
```

Edit `~/Library/Application Support/splash-widget/config.env` to change provider
URLs, API keys, or the refresh interval. Use one key variable per provider:

```env
# SPLASH_WIDGET_SPLASH_API_KEY=
# SPLASH_WIDGET_OMLX_API_KEY=
# SPLASH_WIDGET_STRATA_API_KEY=
```

Uncomment the appropriate line(s) and enter values directly in that file, or
use `${ENV_VAR_NAME}` references. The widget never logs key values or writes
them to defaults, menu titles, or URLs. A kqueue filesystem watcher signals
the UI drain when the file changes; **Config…** also forces an immediate
reload. If kqueue is unavailable, the previous 0.15 s signature check remains
as a fallback. The refresh interval can also be set with
`SPLASH_WIDGET_REFRESH_INTERVAL` (or `SPLASH_WIDGET_INTERVAL`).

For Strata, a standard server root uses `/v1/telemetry`; a configured API base
already ending in `/v1` uses `/telemetry`. Remote plain HTTP is never used with
an API key—use HTTPS or a local SSH tunnel for authenticated remote monitoring.
Redirects are refused and telemetry responses are limited to 2 MiB.

## How the numbers work

- **Splash:** windowed rates from cumulative prefill/decode counter deltas;
  lifetime gauges are not used for the live readout.
- **oMLX:** sums nonnegative live prefill/generation speeds across all models
  and requests; `/api/status` supplies liveness and request counts.
- **Strata:** displays engine-reported `rates.prefill_tok_s` and
  `rates.answer_tok_s`; these are not represented as aggregate multi-request
  throughput.
- Idle is `0`; unknown/unreachable is `–`; authentication failure is shown
  separately as `auth required`.

## Development

```bash
uv venv --python 3.12 && uv pip install -e .
.venv/bin/python -m unittest discover tests   # no external server needed
```

`AGENTS.md` documents the architecture and the PyObjC traps that constrain
rendering, timers, click targets, and panel lifecycle. Visual verification of
menu-bar layout and colors requires the user.

## Notes

- Unofficial community tool; not affiliated with inco AI or the providers.
- The panel is a borderless `NSWindow`, not an `NSPopover`.
- Launch-at-login and a self-contained `.app` bundle remain planned (M4).

## License

No license file yet — see the repo owner for terms.
