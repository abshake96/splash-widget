"""Menu-bar title formatting (oMLX-style) + fixed-size stacked glyph image."""

from __future__ import annotations

from typing import Optional

GLYPH_FONT_SIZE = 9.0
GLYPH_PAD_X = 2.0     # left inset before the "P:"/"T:" labels
GLYPH_PAD_RIGHT = 2.0 # right inset after the value
GLYPH_LINE_H = 10.0   # per-line height; two lines stack within the image


def format_tps(value: Optional[float]) -> str:
    if value is None:
        return "–"  # unknown (server down), deliberately not "0"
    v = abs(value)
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


def _text_attrs(font) -> dict:
    """Text-drawing attributes: the given font, black ink (template mode
    recolors it for dark/light menu bars)."""
    from AppKit import NSColor, NSFontAttributeName, NSForegroundColorAttributeName

    return {
        NSFontAttributeName: font,
        NSForegroundColorAttributeName: NSColor.blackColor(),
    }


def render_glyph(prefill: Optional[float], decode: Optional[float]):
    """Rasterize the two-line 'P: 737tk/s' / 'T: 172tk/s' readout into a
    fixed-size template NSImage (oMLX MenubarMetricGlyph equivalent).

    Fixed image size means the menu-bar width never changes as digits come
    and go; template mode adapts to dark/light menu bars. The label ("P:")
    is regular weight; the number and unit are bold (oMLX look).
    """
    from AppKit import (
        NSBezierPath,
        NSColor,
        NSImage,
        NSAttributedString,
        NSMakePoint,
    )
    from Foundation import NSSize

    label_attrs = _text_attrs(mono_font(GLYPH_FONT_SIZE))
    value_attrs = _text_attrs(mono_font(GLYPH_FONT_SIZE, bold=True))

    # Measure the widest line so the image is exactly as wide as needed.
    probe = NSAttributedString.alloc().initWithString_attributes_(
        "P: 12.3ktk/s", value_attrs
    )
    glyph_w = GLYPH_PAD_X + probe.size().width + GLYPH_PAD_RIGHT
    glyph_h = GLYPH_LINE_H * 2.0

    image = NSImage.alloc().initWithSize_(NSSize(glyph_w, glyph_h))
    image.lockFocus()
    try:
        NSColor.clearColor().set()
        NSBezierPath.fillRect_(((0.0, 0.0), (glyph_w, glyph_h)))
        # Non-flipped bitmap coords: y grows upward, so line 0 (P) is on top.
        for i, (label, value) in enumerate((("P:", prefill), ("T:", decode))):
            baseline_y = glyph_h - GLYPH_LINE_H * (i + 1)
            label_text = NSAttributedString.alloc().initWithString_attributes_(
                f"{label} ", label_attrs
            )
            value_text = NSAttributedString.alloc().initWithString_attributes_(
                format_tps_unit(value), value_attrs
            )
            label_text.drawAtPoint_(NSMakePoint(GLYPH_PAD_X, baseline_y))
            value_text.drawAtPoint_(
                NSMakePoint(GLYPH_PAD_X + label_text.size().width, baseline_y)
            )
    finally:
        image.unlockFocus()
    image.setTemplate_(True)
    return image