"""PyObjC/AppKit views for the stats panel, oMLX-style.

Pure view layer: a translucent rounded panel (PanelView), dot+label metric
rows and two rolling sparkline graphs built from the 60-sample ring buffers.
The window/tween/anchor lifecycle lives in ``panel.py`` (StatsPanel).

PyObjC notes learned the hard way:
- Every argument-taking method on an NSView subclass becomes an ObjC selector,
  so view classes expose only selector-shaped methods (trailing underscore);
  panel-building logic lives in plain module functions.
- drawRect_ receives the dirty region in the PARENT's coordinates; always draw
  within self.bounds().
"""

from __future__ import annotations

import objc
from AppKit import (
    NSBezierPath,
    NSColor,
    NSMakeRect,
    NSTextField,
    NSView,
)

from .glyph import format_tps
from .rates import Rates, RateTracker

ROW_H = 22.0
LABEL_H = 16.0
GRAPH_H = 40.0
PAD = 14.0
WIDTH = 260.0
HEIGHT = 236.0  # fits: header + 2 metric rows + 2 graph sections + padding


class SparklineView(NSView):
    """Polyline of a ring buffer, auto-scaled. oMLX MetricSparkline equivalent."""

    def initWithFrame_(self, frame):
        self = objc.super(SparklineView, self).initWithFrame_(frame)
        if self is not None:
            self._values = []
            self._color = NSColor.systemBlueColor()
        return self

    def setValues_(self, values):
        self._values = list(values)
        self.needsDisplay = True

    def setColor_(self, color):
        self._color = color
        self.needsDisplay = True

    def drawRect_(self, _rect):
        # NB: the rect passed to drawRect_ is the dirty region in the
        # *parent's* coordinates; always draw within the view's own bounds.
        b = self.bounds()
        values = getattr(self, "_values", [])
        color = getattr(self, "_color", NSColor.systemBlueColor())

        # Baseline
        NSColor.separatorColor().set()
        baseline = NSBezierPath.bezierPath()
        baseline.setLineWidth_(1.0)
        baseline.moveToPoint_((0, 0.5))
        baseline.lineToPoint_((b.size.width, 0.5))
        baseline.stroke()

        if len(values) < 2:
            return
        vmax = max(values)
        if vmax <= 0:
            vmax = 1.0
        w = b.size.width
        h = b.size.height
        n = len(values)
        path = NSBezierPath.bezierPath()
        path.setLineWidth_(1.5)
        for i, v in enumerate(values):
            x = w * i / (n - 1)
            y = h * min(v / vmax, 1.0)
            if i == 0:
                path.moveToPoint_((x, y))
            else:
                path.lineToPoint_((x, y))
        color.set()
        path.stroke()


class DotView(NSView):
    """Small filled circle for the metric rows (oMLX blue/green dots)."""

    def initWithColor_(self, color):
        self = objc.super(DotView, self).init()
        if self is not None:
            self._color = color
        return self

    def drawRect_(self, _rect):
        b = self.bounds()
        # CGRect.inset doesn't exist in this PyObjC build; shrink manually.
        inner = NSMakeRect(1.5, 1.5, b.size.width - 3.0, b.size.height - 3.0)
        path = NSBezierPath.bezierPathWithOvalInRect_(inner)
        getattr(self, "_color", NSColor.systemBlueColor()).set()
        path.fill()


class PanelView(NSView):
    """Flipped panel drawing a rounded-rect background.

    The window is transparent; this view paints the panel shape (filled with
    a translucent window-background color). A CAShapeLayer mask over an
    NSVisualEffectView was tried for a caret/blur but traps during layer
    rendering on this macOS/PyObjC combo — plain path drawing is the robust
    equivalent.
    """

    CORNER_RADIUS = 14.0

    def isFlipped(self):
        return True

    def drawRect_(self, _rect):
        # NB: draw within self.bounds() — the rect argument is the parent's
        # dirty region, not our coordinate space.
        b = self.bounds()
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            ((0.0, 0.0), (b.size.width, b.size.height)),
            self.CORNER_RADIUS,
            self.CORNER_RADIUS,
        )
        # Translucent fill; windowBackgroundColor is dynamic (dark/light).
        fill = NSColor.windowBackgroundColor().colorWithAlphaComponent_(0.92)
        fill.set()
        path.fill()
        # Subtle outline like oMLX's panel edge.
        NSColor.separatorColor().set()
        path.setLineWidth_(1.0)
        path.stroke()


def _add_text(view, text, x, y, w, size=12.0, bold=False, color=None,
              align=None, mono=False):
    """Left- (default) or right-aligned label field at (x, y, w, ROW_H)."""
    from .glyph import mono_font

    if mono:
        font = mono_font(size)
    else:
        from AppKit import NSFont

        font = NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size)
    label = NSTextField.alloc().initWithFrame_(NSMakeRect(x, y, w, ROW_H))
    label.setStringValue_(text)
    label.setEditable_(False)
    label.setBezeled_(False)
    label.setDrawsBackground_(False)
    label.setFont_(font)
    label.setTextColor_(color if color is not None else NSColor.labelColor())
    if align is not None:
        label.setAlignment_(align)
    view.addSubview_(label)
    return label


def build_panel(view, rates: Rates, tracker: RateTracker, status_extra: str) -> None:
    """(Re)build the panel content. Call each time the panel opens.

    The view is flipped, so y is measured from the top and rows advance
    downward.
    """
    from AppKit import NSTextAlignmentCenter, NSTextAlignmentRight

    for sub in list(view.subviews()):
        sub.removeFromSuperview()

    y = PAD

    # Centered blue header (oMLX "LIVE ACTIVITY" style).
    _add_text(view, "SPLASH", PAD, y, WIDTH - 2 * PAD, size=11.0, bold=True,
              color=NSColor.systemBlueColor(), align=NSTextAlignmentCenter)
    y += ROW_H + 4

    if status_extra:
        _add_text(view, status_extra, PAD, y, WIDTH - 2 * PAD, size=11.0,
                  color=NSColor.secondaryLabelColor(), align=NSTextAlignmentCenter)
        y += ROW_H

    # Fixed value columns (right to left) so numbers, units and averages
    # line up vertically across rows regardless of digit count.
    # Widths measured: 'Decode' bold12 = 45.7pt (+ field insets ~4),
    # '12.3k' mono11 = 27.7, 'tk/s' = 19.3, '(avg 12.3k)' = 57.9.
    avg_w = 64.0
    unit_w = 22.0
    num_w = 34.0
    x_avg = WIDTH - PAD - avg_w
    x_unit = x_avg - 6.0 - unit_w
    x_num = x_unit - 5.0 - num_w

    def metric_row(dot_color, name, live, avg):
        nonlocal y
        # Inside a flipped view, NSTextFieldCell draws glyphs TOP-aligned:
        # cap-center sits at ascender - capHeight/2 ~= 7.4pt below the frame
        # top (12pt bold system font). Center the dot on that. (Without a
        # flipped parent the cell is BOTTOM-aligned — measured offscreen —
        # which is why an earlier guess of 15pt was wrong.)
        from AppKit import NSFont

        font = NSFont.boldSystemFontOfSize_(12.0)
        cap_center = font.ascender() - font.capHeight() / 2.0
        dot_size = 9.0
        dot = DotView.alloc().initWithColor_(dot_color)
        dot.setFrame_(NSMakeRect(PAD + 1, y + cap_center - dot_size / 2.0,
                                 dot_size, dot_size))
        view.addSubview_(dot)
        _add_text(view, name, PAD + 16, y, x_num - PAD - 20, size=12.0, bold=True)
        # Number: right-aligned mono so it ends at the unit column's edge.
        _add_text(view, format_tps(live), x_num, y, num_w, size=11.0,
                  align=NSTextAlignmentRight, mono=True)
        # Unit at a fixed x: "tk/s" lines up across rows.
        _add_text(view, "tk/s", x_unit, y, unit_w, size=11.0,
                  color=NSColor.secondaryLabelColor())
        avg_text = f"(avg {format_tps(avg)})" if avg else ""
        # Avg left-aligned at a fixed x: "(avg " prefix constant, so the
        # numbers start in the same column.
        _add_text(view, avg_text, x_avg, y, avg_w, size=11.0,
                  color=NSColor.secondaryLabelColor(), mono=True)
        y += ROW_H

    metric_row(NSColor.systemBlueColor(), "Prefill", rates.prefill_live, rates.prefill_avg)
    metric_row(NSColor.systemGreenColor(), "Decode", rates.decode_live, rates.decode_avg)

    def graph_section(label_text, color, values):
        nonlocal y
        y += 4
        _add_text(view, label_text, PAD, y, WIDTH - 2 * PAD, size=10.0,
                  color=NSColor.secondaryLabelColor())
        y += LABEL_H
        graph = SparklineView.alloc().initWithFrame_(
            NSMakeRect(PAD, y, WIDTH - 2 * PAD, GRAPH_H)
        )
        graph.setColor_(color)
        view.addSubview_(graph)
        graph.setValues_(list(values))
        y += GRAPH_H + 4

    graph_section(
        "PREFILL tok/s", NSColor.systemBlueColor(), tracker.prefill_history
    )
    graph_section(
        "DECODE tok/s", NSColor.systemGreenColor(), tracker.decode_history
    )
