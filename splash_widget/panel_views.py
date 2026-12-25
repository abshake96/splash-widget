"""PyObjC/AppKit views for the multi-provider stats panel.

Pure view layer: a translucent rounded panel (PanelView), dot+label metric
rows and independent sparklines. A drawn X close control lives in the same
view layer; the window/tween/anchor lifecycle lives in ``panel.py`` (StatsPanel).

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
    NSMakePoint,
    NSMakeRect,
    NSTextField,
    NSView,
)

from .glyph import format_tps_unit, mono_font, provider_nscolor
from .providers import PROVIDER_LABELS, PROVIDER_ORDER, ProviderSnapshot

ROW_H = 22.0
LABEL_H = 16.0
PAD = 14.0
PROVIDER_PANEL_WIDTH = 380.0
PROVIDER_PANEL_HEIGHT = 224.0
PROVIDER_GAP = 8.0
CLOSE_BUTTON_SIZE = 24.0
CLOSE_BUTTON_GAP = 8.0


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


class LabelView(NSView):
    """Inset-free single-line label drawn directly in drawRect_.

    NSTextField cells add ~2pt insets per side and truncate at the frame
    edge, which kept clipping numbers and units even when measured widths
    fit. Drawing the string ourselves gives exact control.
    The view is NOT flipped (parent is), so y-up drawing applies.
    """

    def initWithText_font_color_right_(self, text, font, color, right):
        self = objc.super(LabelView, self).init()
        if self is not None:
            self._text = text
            self._font = font
            self._color = color
            self._right = bool(right)
        return self

    def drawRect_(self, _rect):
        from AppKit import NSFontAttributeName, NSForegroundColorAttributeName, NSAttributedString

        b = self.bounds()
        size = _text_size(self._text, self._font)
        x = b.size.width - size.width if self._right else 0.0
        # Vertically center the line box: baseline = h/2 - (asc+desc)/2.
        asc, desc = self._font.ascender(), self._font.descender()
        baseline = b.size.height / 2.0 - (asc + desc) / 2.0
        astr = NSAttributedString.alloc().initWithString_attributes_(
            self._text,
            {NSFontAttributeName: self._font,
             NSForegroundColorAttributeName: self._color},
        )
        astr.drawAtPoint_(NSMakePoint(x, baseline))


def _text_size(text, font):
    """Rendered size of a string in a font (no field insets involved)."""
    from AppKit import NSFontAttributeName, NSAttributedString

    a = NSAttributedString.alloc().initWithString_attributes_(
        text, {NSFontAttributeName: font}
    )
    return a.size()


def _provider_status_text(state) -> str:
    if state.error == "insecure_transport":
        return "HTTPS required"
    if state.error == "unsupported_schema":
        return "schema error"
    if state.auth_required:
        return "auth required"
    if not state.online:
        return "offline"
    if state.busy is True:
        return "online · busy"
    if state.busy is False:
        return "online · idle"
    return "online · busy ?"


class CloseButtonView(NSView):
    """Drawn X control; mouse-down closes through the panel controller."""

    def initWithController_(self, controller):
        self = objc.super(CloseButtonView, self).init()
        if self is not None:
            self._controller = controller
        return self

    def acceptsFirstResponder(self):
        return True

    def mouseDown_(self, _event) -> None:
        self._controller.close()

    def drawRect_(self, _rect):
        b = self.bounds()
        background = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            ((0.0, 0.0), (b.size.width, b.size.height)), 6.0, 6.0
        )
        NSColor.secondaryLabelColor().colorWithAlphaComponent_(0.18).set()
        background.fill()
        NSColor.separatorColor().set()
        background.stroke()

        inset = 6.0
        x_path = NSBezierPath.bezierPath()
        x_path.setLineWidth_(2.0)
        x_path.moveToPoint_((inset, inset))
        x_path.lineToPoint_((b.size.width - inset, b.size.height - inset))
        x_path.moveToPoint_((b.size.width - inset, inset))
        x_path.lineToPoint_((inset, b.size.height - inset))
        NSColor.labelColor().set()
        x_path.stroke()


def _add_close_button(view, controller):
    """Add the drawn X control to the panel."""
    if controller is None:
        return None
    button = CloseButtonView.alloc().initWithController_(controller)
    button.setFrame_(
        NSMakeRect(
            PROVIDER_PANEL_WIDTH - PAD - CLOSE_BUTTON_SIZE,
            PAD,
            CLOSE_BUTTON_SIZE,
            CLOSE_BUTTON_SIZE,
        )
    )
    view.addSubview_(button)
    return button


def build_provider_panel(view, states, trackers, close_controller=None) -> None:
    """Build three compact provider columns with independent histories.

    Direct LabelView drawing avoids NSTextField insets/truncation; per-column
    status is used instead of a long, truncation-prone global status line.
    """
    from AppKit import NSFont

    for sub in list(view.subviews()):
        sub.removeFromSuperview()

    # Global header, leaving room for the explicit close button.
    _add_text(
        view, "PROVIDERS", PAD, PAD,
        PROVIDER_PANEL_WIDTH - 2 * PAD - CLOSE_BUTTON_SIZE - CLOSE_BUTTON_GAP,
        size=11.0, bold=True, color=NSColor.labelColor(),
    )
    _add_close_button(view, close_controller)
    header_y = PAD + ROW_H + 4
    status_y = header_y + LABEL_H + 2
    row_p_y = status_y + LABEL_H + 4
    row_t_y = row_p_y + ROW_H
    graph_p_label_y = row_t_y + ROW_H
    graph_p_y = graph_p_label_y + LABEL_H + 2
    graph_t_label_y = graph_p_y + 24.0 + 4
    graph_t_y = graph_t_label_y + LABEL_H + 2

    col_w = (
        PROVIDER_PANEL_WIDTH - 2 * PAD - 2 * PROVIDER_GAP
    ) / 3.0
    name_font = NSFont.boldSystemFontOfSize_(11.0)
    status_font = mono_font(9.0)
    row_font = mono_font(10.0, bold=True)
    value_font = mono_font(10.0)

    def direct_label(text, x, y, w, h, font, color, right=False):
        label = LabelView.alloc().initWithText_font_color_right_(
            text, font, color, right
        )
        label.setFrame_(NSMakeRect(x, y, w, h))
        view.addSubview_(label)
        return label

    for index, name in enumerate(PROVIDER_ORDER):
        state = states.get(name)
        if state is None:
            state = ProviderSnapshot.unknown(name)
        tracker = trackers.get(name) if trackers is not None else None
        x = PAD + index * (col_w + PROVIDER_GAP)
        color = provider_nscolor(name)

        direct_label(
            PROVIDER_LABELS[name], x, header_y, col_w, LABEL_H, name_font, color,
        )
        direct_label(
            _provider_status_text(state), x, status_y, col_w, LABEL_H,
            status_font, NSColor.secondaryLabelColor(),
        )

        for row_y, metric, live in (
            (row_p_y, "P", state.prefill_live),
            (row_t_y, "T", state.decode_live),
        ):
            dot = DotView.alloc().initWithColor_(color)
            dot.setFrame_(
                NSMakeRect(x + 1, row_y + (ROW_H - 9.0) / 2.0, 9.0, 9.0)
            )
            view.addSubview_(dot)
            direct_label(metric, x + 14, row_y, 14, ROW_H, row_font, color)
            direct_label(
                format_tps_unit(live), x + 30, row_y, col_w - 30, ROW_H,
                value_font, NSColor.labelColor(), right=True,
            )

        direct_label(
            "P tok/s", x, graph_p_label_y, col_w, LABEL_H,
            status_font, NSColor.secondaryLabelColor(),
        )
        graph_p = SparklineView.alloc().initWithFrame_(
            NSMakeRect(x, graph_p_y, col_w, 24.0)
        )
        graph_p.setColor_(color)
        view.addSubview_(graph_p)
        graph_p.setValues_(list(tracker.prefill_history) if tracker else [])

        direct_label(
            "T tok/s", x, graph_t_label_y, col_w, LABEL_H,
            status_font, NSColor.secondaryLabelColor(),
        )
        graph_t = SparklineView.alloc().initWithFrame_(
            NSMakeRect(x, graph_t_y, col_w, 24.0)
        )
        graph_t.setColor_(color)
        view.addSubview_(graph_t)
        graph_t.setValues_(list(tracker.decode_history) if tracker else [])
