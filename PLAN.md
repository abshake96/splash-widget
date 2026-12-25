# splash-widget — Plan

A macOS menu-bar observer for **Splash, oMLX, and Strata** live prefill/decode
throughput. **Stack: Python 3.12 + rumps/PyObjC**; no server control.

## Architecture

```
splash-widget/
├── PLAN.md
├── pyproject.toml
├── splash_widget/
│   ├── __main__.py          # rumps app, settings menus, provider drain
│   ├── providers.py         # provider DTOs, shared parsing/metadata, URL helpers, histories
│   ├── provider_client.py   # read-only HTTP + Splash/oMLX/Strata adapters
│   ├── provider_poller.py   # independent per-provider worker/backoff
│   ├── client.py            # Splash /status parser + active-request state
│   ├── rates.py             # Splash windowed counter-delta rates
│   ├── discovery.py         # Splash runtime-record port discovery
│   ├── glyph.py             # fixed 3-column x 2-row color NSImage
│   ├── panel.py             # borderless NSWindow + animation lifecycle
│   └── panel_views.py       # provider columns, dots, labels, sparklines
└── tests/
```

### Provider pipeline

1. Each provider has its own configuration, adapter, worker thread, snapshot,
   and 60-sample history. A slow remote provider cannot block the others.
2. Splash retains counter-delta live rates; lifetime-average gauges are not
   used for the display. `active_requests` determines busy state.
3. oMLX polls `/api/status` and `/admin/api/activity`; live rates are summed
   across models/requests, with optional admin login/cookie retry.
4. Strata 0.2.41+ polls schema-v1 `/v1/telemetry`; `rates.prefill_tok_s` and
   `rates.answer_tok_s` are reported rates, not invented aggregate throughput.
   `work.active` and slot states determine busy state.
5. Worker results are queued newest-per-provider and drained on the main run
   loop. Repaint is signature-gated, including online/busy/auth state.

### UI

- **Menu bar:** fixed-size, non-template color image with three compact provider
  columns (`SP`, `OM`, `ST`) and two rows (`P:`, `T:`). Menu-bar values omit
  units for width; the panel retains `tk/s`. Large values compact to `k`/`M`/`B`
  or scientific notation. State markers are `*` busy, `?` busy unknown,
  `-` offline, `!` auth required.
- **Click:** rumps status-item menu with read-only **Splash**, **oMLX**, and
  **Strata** URL rows, plus **Stats…**, **Config…**, and **Quit**.
- **Config…:** opens `~/Library/Application Support/splash-widget/config.env`
  in TextEdit; saved changes reload automatically.
- **Stats…:** animated translucent panel with per-provider status, P/T rows,
  dots, and independent sparklines. It stays open until the drawn **X**
  control is clicked; outside clicks and repeated Stats activation do not
  close it, and Stats can reopen it after closing. The borderless `NSWindow`
  approach is retained because `NSPopover` is unreliable here.

### Settings and transport

- URLs persist in `NSUserDefaults`; optional environment overrides are
  `SPLASH_WIDGET_SPLASH_URL`, `SPLASH_WIDGET_OMLX_URL`, and
  `SPLASH_WIDGET_STRATA_URL`.
- API keys come from environment references or the user-managed private
  `config.env` file; they are never logged or written to defaults, menu titles,
  or URLs. Refresh can also be set with `SPLASH_WIDGET_REFRESH_INTERVAL`.
- Strata standard roots append `/v1/telemetry`; a base already ending in
  `/v1` appends only `/telemetry`. Redirects are refused and JSON responses
  are bounded to 2 MiB.
- Remote plain HTTP is never used with an API key. Use HTTPS or a local SSH
  tunnel when credentials are required.

## Milestones

- **M0 — Scaffold**: venv, package, rumps app. [done]
- **M1 — Splash metrics live**: poller, client, counter-delta rates. [done]
- **M2 — Robustness**: nil-vs-zero, backoff, discovery, formatting. [done]
- **M3 — Panel**: click-to-expand stats and sparklines. [done]
- **M5 — Multi-provider**: adapters, independent polling, settings, 3×2 color
  glyph and provider panel. [implemented; user visual verification pending]
- **M4 — Ship**: PyInstaller `.app` bundle and optional launch-at-login.
  [not started]

## Decisions (locked)

- Pure observer; never start, stop, restart, or configure a provider server.
- Online and busy are separate states; idle `0` and unknown `–` stay distinct.
- URLs and API keys are configurable per provider.
- No nested oMLX→Splash attribution and no provider-rate summing across engines.
- Project name is not important for this work.

## Non-goals

- Starting/stopping any inference server. Prometheus ingestion. Nested
  oMLX→Splash engine attribution. Launch-at-login/bundling until M4.
