"""Formatting and fixed-size multi-provider menu-bar glyph rendering."""

from __future__ import annotations

from typing import Optional

from .providers import (
    PROVIDER_ABBREVIATIONS,
    PROVIDER_COLORS,
    PROVIDER_ORDER,
    ProviderSnapshot,
)

GLYPH_LINE_H = 10.0


def format_tps(value: Optional[float]) -> str:
    if value is None:
        return "–"  # unknown (server down), deliberately not "0"
    v = abs(value)
    if v >= 1_000_000_000_000:
        # Scientific notation keeps even extreme values inside a fixed cell.
        return f"{value:.1e}"
    if v >= 1_000_000_000:
        return f"{value / 1_000_000_000:.1f}B"
    if v >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if v >= 10_000:
        return f"{value / 1000:.1f}k"
    if v >= 1_000:
        return f"{value:,.0f}"
    return f"{value:.0f}"


def format_tps_unit(value: Optional[float]) -> str:
    """oMLX-style value with unit: '131tk/s', '12.3ktk/s', '–' when unknown."""
    if value is None:
        return "–"
    return f"{format_tps(value)}tk/s"


def mono_font(size: float, bold: bool = False):
    """Monospaced system font, optionally bold.

    This PyObjC build lacks monospacedDigitSystemFontOfSize_, so derive the
    variant from the system font's descriptor.
    """
    from AppKit import NSFont, NSFontDescriptorTraitBold, NSFontDescriptorTraitMonoSpace

    base = NSFont.systemFontOfSize_(size)
    traits = NSFontDescriptorTraitMonoSpace
    if bold:
        traits |= NSFontDescriptorTraitBold
    try:
        font = base.fontWithDescriptor_size_(
            base.fontDescriptor().fontDescriptorWithSymbolicTraits_(traits), size
        )
    except Exception:
        font = None
    return font if font is not None else base


def _text_attrs(font, color=None) -> dict:
    """Text-drawing attributes with an optional explicit ink color."""
    from AppKit import NSColor, NSFontAttributeName, NSForegroundColorAttributeName

    return {
        NSFontAttributeName: font,
        NSForegroundColorAttributeName: color if color is not None else NSColor.blackColor(),
    }


# --- Multi-provider glyph -------------------------------------------------

GLYPH_GAP = 3.0
GLYPH_OUTER_PAD = 1.0
PROVIDER_GLYPH_PAD_X = 1.0
PROVIDER_GLYPH_FONT_SIZE = 8.5
PROVIDER_GLYPH_H = GLYPH_LINE_H * 2.0

# The display contract is at most four prefill digits and three decode
# digits. Derive the probes through format_tps() so thousands separators and
# other formatting remain part of the fixed-width layout.
GLYPH_PREFILL_DIGITS = 4
GLYPH_DECODE_DIGITS = 3
GLYPH_VALUE_PROBES = (
    format_tps(10 ** GLYPH_PREFILL_DIGITS - 1),
    format_tps(10 ** GLYPH_DECODE_DIGITS - 1),
)


def _provider_state(states, name: str) -> ProviderSnapshot:
    state = states.get(name)
    return state if state is not None else ProviderSnapshot.unknown(name)


def provider_glyph_marker(state: ProviderSnapshot) -> str:
    """Fixed-width state marker: *=busy, ?=unknown, -=offline, !=auth."""
    if state.auth_required:
        return "!"
    if not state.online:
        return "-"
    if state.busy is True:
        return "*"
    if state.busy is False:
        return ""
    return "?"


def _provider_glyph_values(states, formatter) -> tuple:
    return tuple(
        (
            PROVIDER_ABBREVIATIONS[name],
            formatter(_provider_state(states, name).prefill_live),
            formatter(_provider_state(states, name).decode_live),
        )
        for name in PROVIDER_ORDER
    )


def provider_glyph_text(states) -> tuple:
    """Pure text/layout data for the three provider columns, with units."""
    return _provider_glyph_values(states, format_tps_unit)


def provider_glyph_signature(states) -> tuple:
    """Include reachability/busy/auth as well as the visible values."""
    return tuple(
        (
            name,
            _provider_state(states, name).online,
            _provider_state(states, name).busy,
            _provider_state(states, name).auth_required,
            format_tps(_provider_state(states, name).prefill_live),
            format_tps(_provider_state(states, name).decode_live),
        )
        for name in PROVIDER_ORDER
    )


def provider_glyph_compact_text(states) -> tuple:
    """Compact menu-bar text; explicit units remain in the expanded panel."""
    return _provider_glyph_values(states, format_tps)


def provider_nscolor(name: str):
    """Return the shared provider color from AppKit."""
    from AppKit import NSColor

    return getattr(NSColor, PROVIDER_COLORS[name])()


def render_provider_glyph(states):
    """Rasterize a fixed-size, non-template 3-column x 2-row color image.

    Template mode would discard the provider colors.  Width is measured from
    the worst-case compact values for the supported digit ranges, so normal
    digit changes cannot change the status-item width.  Label/value drawing
    remains inside each fixed cell.
    """
    from AppKit import (
        NSBezierPath,
        NSColor,
        NSImage,
        NSAttributedString,
        NSMakePoint,
    )
    from Foundation import NSSize

    label_font = mono_font(PROVIDER_GLYPH_FONT_SIZE)
    value_font = mono_font(PROVIDER_GLYPH_FONT_SIZE, bold=True)
    label_color = NSColor.labelColor()
    label_attrs = _text_attrs(label_font, label_color)
    value_attrs = _text_attrs(value_font, label_color)

    abbr_probe = NSAttributedString.alloc().initWithString_attributes_(
        "SP! ", _text_attrs(label_font, NSColor.systemBlueColor())
    )
    metric_probe = NSAttributedString.alloc().initWithString_attributes_(
        "P:", label_attrs
    )
    # Use the supported numeric limits rather than a large compact-unit
    # example. The larger of the P/T probes is shared by both rows, keeping
    # value positions aligned without reserving decode's unused width twice.
    value_probes = [
        NSAttributedString.alloc().initWithString_attributes_(
            text, value_attrs
        )
        for text in GLYPH_VALUE_PROBES
    ]
    value_width = max(probe.size().width for probe in value_probes)
    col_w = (
        abbr_probe.size().width
        + metric_probe.size().width
        + value_width
        + 2 * PROVIDER_GLYPH_PAD_X
    )
    glyph_w = 3 * col_w + 2 * GLYPH_GAP + 2 * GLYPH_OUTER_PAD
    glyph_h = PROVIDER_GLYPH_H

    image = NSImage.alloc().initWithSize_(NSSize(glyph_w, glyph_h))
    image.lockFocus()
    try:
        NSColor.clearColor().set()
        NSBezierPath.fillRect_(((0.0, 0.0), (glyph_w, glyph_h)))
        for column, name in enumerate(PROVIDER_ORDER):
            state = _provider_state(states, name)
            color = provider_nscolor(name)
            abbr_attrs = _text_attrs(label_font, color)
            x = GLYPH_OUTER_PAD + column * (col_w + GLYPH_GAP)
            for row, (metric, value) in enumerate((
                ("P:", state.prefill_live),
                ("T:", state.decode_live),
            )):
                baseline_y = glyph_h - GLYPH_LINE_H * (row + 1)
                abbr = NSAttributedString.alloc().initWithString_attributes_(
                    PROVIDER_ABBREVIATIONS[name]
                    + provider_glyph_marker(state)
                    + " ",
                    abbr_attrs,
                )
                metric_text = NSAttributedString.alloc().initWithString_attributes_(
                    metric, label_attrs
                )
                value_text = NSAttributedString.alloc().initWithString_attributes_(
                    format_tps(value), value_attrs
                )
                text_x = x + PROVIDER_GLYPH_PAD_X
                abbr.drawAtPoint_(NSMakePoint(text_x, baseline_y))
                # Use measured fixed label widths, not the actual marker or
                # value widths, so every column remains vertically aligned.
                metric_x = x + PROVIDER_GLYPH_PAD_X + abbr_probe.size().width
                value_x = metric_x + metric_probe.size().width
                metric_text.drawAtPoint_(NSMakePoint(metric_x, baseline_y))
                value_text.drawAtPoint_(NSMakePoint(value_x, baseline_y))
    finally:
        image.unlockFocus()
    image.setTemplate_(False)
    return image
