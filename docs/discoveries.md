# Discoveries and observations

Detailed context behind the compact `AGENTS.md`. Keep current instructions there;
put longer investigations, historical observations, and verification caveats here.

## Evidence labels

- **Current** — confirmed against the current source or tests.
- **Historical** — carried over from earlier notes or research; not re-verified in
  this pass.
- **Visual** — requires user-led AppKit verification; unit tests cannot prove it.

## Current code-backed observations

- **Panel lifecycle:** `StatsPanel` uses a borderless `NSWindow`. The drawn X calls
  `StatsPanel.close()` through `CloseButtonView.mouseDown_`. Outside clicks and
  repeated Stats activation do not close a visible panel; Stats can reopen it
  after closing. Covered by `tests/test_panel_lifecycle.py` with fakes (**Current**).
- **Timer startup:** the setup timer starts in `run()`, and the drain timer starts
  in `_post_launch()`. Constructing timers in `__init__` is not the current pattern
  (**Current**).
- **Glyph replacement:** push an `NSImage` through
  `self._nsapp._app["_icon_nsimage"]`, then call `self._nsapp.setStatusBarIcon()`.
  The status item is `self._nsapp.nsstatusitem`; the rumps `icon` setter accepts
  file paths, not an `NSImage` (**Current**).
- **Rate details:** a positive wall-time delta with nonnegative token delta gives
  a windowed rate; zero wall-time delta gives idle `0`; a reset can produce
  unknown/fallback values. Inactive phases force `0`, overriding stale batch
  gauges. Unknown samples are rolled into history as `0` so timelines remain
  contiguous (**Current**, with tests in `tests/test_metrics.py`).
- **History details:** `ProviderTracker` clears a provider's history when a
  non-`None` instance ID changes. A missing instance ID does not clear the last
  known identity (**Current**).
- **Discovery details:** Splash runtime records can be stale. Candidates are
  probed at `/status` with a 0.5 s timeout, ordered by record mtime, and fall back
  to port `8002` when none answer (**Current**).

## Historical PyObjC/AppKit notes

These are preserved so they are not lost, but they are not all freshly verified.
Re-test before changing the corresponding implementation.

| Observation | Current workaround | Status |
| --- | --- | --- |
| `NSPopover.showRelativeToRect_` was reported to silently no-op in an unbundled process. | Use the existing borderless `NSWindow` panel. | Historical; visual re-check needed. |
| Plain Python ObjC action targets were reported to be dropped. | Keep the drawn X path through `CloseButtonView.mouseDown_` to `StatsPanel.close()`. | Historical; current path is code-backed. |
| `drawRect_`'s rectangle is the dirty region in the parent's coordinates. | Draw within `self.bounds()`. | Documented in current source; runtime behavior not re-tested. |
| A Python exception inside `drawRect_` was reported to become an ObjC exception during transaction flush and crash the app. | Guard drawing code and verify it visually. | Historical. |
| `NSTextFieldCell` alignment varies with the parent's flipped state. | Current panel uses direct label drawing in `LabelView` for exact placement; avoid assuming cell alignment. | Historical/current mix; visual re-check needed. |
| A `CAShapeLayer` mask over `NSVisualEffectView` was reported to trap during layer rendering. | Use plain `NSBezierPath` fills as in `PanelView`. | Historical. |
| `NSWindow.animator()` was reported not to animate borderless windows reliably. | Keep the retained timer-driven `_tween`. | Historical; current tween is code-backed. |
| The status-bar window frame was reported to be degenerate, making `convertRectToScreen_` unreliable. | Record status-item click x with the non-intercepting monitor; use screen/status-bar geometry for y. | Historical; current anchoring is code-backed. |
| `rumps.Timer` was reported to fire only after `.start()` on the driving run loop. | Start timers from the current run-loop entry points, not `__init__`. | Current pattern; runtime behavior not re-tested. |
| Lazy rumps submenus were reported to make `.clear()` on a childless item crash. | Guard with `getattr(item, "_menu", None)` if submenus are changed. | Historical. |

Earlier notes also listed environment-specific missing or problematic APIs:
`NSFont.monospacedDigitSystemFontOfSize_`, `NSTextField.labelWithString_...`,
`CGRect.inset`, `NSBezierPath.closeSubpath`, `NSWindow.setFrame_display_screen_`,
`NSWindow.notifications()`, `CGPathCreateWithRoundedRect` with CGRect arguments,
and `NSColorAttributeName`. Current code uses the alternatives in `glyph.py` and
`panel_views.py`; treat this list as historical until re-verified (**Historical**).

## Runtime and research observations

- `research/splash-engine-findings.md` records a live Splash 1.8.0 investigation
  on `127.0.0.1:8002`, including public `/status` and `/metrics` responses on that
  instance. Do not generalize that authentication observation to every install
  (**Historical/local research**).
- The same research records the `/status` shape and notes that `current_*_batch`
  fields were emitted but undocumented in upstream `docs/api.md` (**Historical**).
- Some files under `research/` refer to an older Splash-only layout, old module
  names such as `poller.py`/`popover.py`, or an old HEAD. Use current source for
  current architecture; those reports are not a reliable current map (**Current
  observation about the notes**).
- `research/` and `IMPLEMENTATION_PLAN.md` are gitignored local-only files. They
  will not be present in a fresh clone; keep durable cross-session notes in this
  tracked file instead.
- The PyInstaller `.app` bundle and launch-at-login remain planned M4 work; no
  bundle build commands should be presented as implemented (**Current**).

## Verification for this documentation pass

- Ran `.venv/bin/python -m unittest discover tests`: **85 tests passed**. The run
  emitted a `ResourceWarning` about an unclosed socket, but there were no failures.
- No external provider was contacted and no real AppKit visual verification was
  performed. UI changes still need user-led run/click/screenshot verification.
