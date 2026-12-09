# splash-widget

A minimal macOS menu-bar widget showing **live prefill and decode throughput
(tokens/sec)** for the [Splash](https://github.com/incoai/splash) inference
engine — in the style of oMLX's menu-bar readout.

```
┌──────────────┐
│ P: 1618tk/s  │   ← fixed-width, two-line menu-bar glyph
│ T:  131tk/s  │      (bold numbers, dark/light adaptive)
└──────────────┘
```

- **Left-click** — stats panel: live + session-average prefill/decode in
  aligned columns, active sparklines (last minute), translucent rounded
  panel with a fade/slide animation. Closes on outside click.
- **Right-click** — menu: server, refresh interval (0.5–3 s), port override,
  quit.
- Pure **observer**: it only reads Splash's public `GET /status` endpoint and
  never starts, stops, or configures the server.

## Requirements

- macOS (Apple Silicon recommended — that's what Splash targets)
- A running [Splash](https://github.com/incoai/splash) server
  (`brew install incoai/tap/splash`, then `splash serve --model …`)
- Python 3.12+

## Install & run

```bash
git clone https://github.com/abshake96/splash-widget && cd splash-widget
python3.12 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m splash_widget        # or: .venv/bin/splash-widget
```

The widget auto-discovers your Splash server from
`~/Library/Application Support/Splash/runtime/serve-*.json` (probing each
candidate port, since stale records are common after crashes), falling back
to port 8002. Override the port from the right-click menu.

Run it in the background:

```bash
nohup .venv/bin/python -m splash_widget > /tmp/splash-widget.log 2>&1 &
```

Launch-at-login and a self-contained `.app` bundle are planned (see
`PLAN.md`, milestone M4).

## How the numbers work

Splash's `/status` metrics include `*_tokens_per_second` gauges, but those are
*lifetime averages since engine start* and lag badly. The widget computes a
**windowed rate** by differencing the cumulative counters
(`decode_output_tokens` / `decode_wall_ms`, etc.) between polls, so the readout
reacts within a second. Idle shows `0`; an unreachable server shows `–`.

## Development

```bash
uv venv --python 3.12 && uv pip install -e .
.venv/bin/python -m unittest discover tests   # 35 tests, no server needed
```

`AGENTS.md` documents the architecture and — importantly — the table of
PyObjC traps this project paid for (missing APIs, flipped-view quirks,
main-thread rules) that constrain any refactor.

## Notes

- Unofficial community tool; not affiliated with inco AI.
- The panel is a borderless `NSWindow`, not an `NSPopover` — popovers silently
  no-op from unbundled Python processes on current macOS (see `AGENTS.md`).

## License

No license file yet — see the repo owner for terms.