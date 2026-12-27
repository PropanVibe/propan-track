"""Adaptive copy buttons with stable progress and confirmation captions."""

from gi.repository import Adw, Gdk, GLib, Gtk

from propan_track.localization import _
from propan_track.ui.geometry import (
    ACTION_GAP, ACTION_HEIGHT, FOOTER_GAP, ICON_GAP, INSET, PAGE_PADDING, WINDOW_MIN_WIDTH,
)


def name(widget, text):
    widget.update_property([Gtk.AccessibleProperty.LABEL], [text])


def describe(widget, text):
    widget.update_property([Gtk.AccessibleProperty.DESCRIPTION], [text])


class Actions(Gtk.Widget):
    """Measure the two real buttons before wrapping, including scaled text."""

    def __init__(self, left, right):
        super().__init__(margin_top=FOOTER_GAP - PAGE_PADDING, margin_bottom=INSET,
                         accessible_role=Gtk.AccessibleRole.GROUP)
        name(self, _("Card actions"))
        self.buttons = (left, right)
        self.stacked = False
        for button in self.buttons:
            button.set_parent(self)

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def detach(self):
        for button in self.buttons:
            button.unparent()
        self.unparent()

    def _widths(self):
        return [b.measure(Gtk.Orientation.HORIZONTAL, -1).natural for b in self.buttons]

    def row_width(self):
        return sum(self._widths()) + ACTION_GAP

    def fit(self, width):
        # On expansion leave a little room before returning to one row.
        # Choose only for a real allocation, never during speculative measures.
        stack, _, _ = self._layout(width)
        if stack != self.stacked:
            self.stacked = stack
            self.queue_resize()

    def _layout(self, width):
        # Keep both captions on one line. Share the row equally whenever
        # possible, lending the longer caption only the space it needs.
        left, right = self._widths()
        space = width - ACTION_GAP
        spare = space - left - right
        # No transition at all if a row fits even at the window minimum.
        slack = INSET if left + right + ACTION_GAP > WINDOW_MIN_WIDTH - 2*INSET else 0
        stack = spare < (slack if self.stacked else 0)
        if stack:
            first = second = width
        else:
            first = max(left, min(space//2, space-right))
            second = space - first
        height = max(b.measure(Gtk.Orientation.VERTICAL, cell).minimum
                     for b, cell in zip(self.buttons, (first, second)))
        return stack, first, height

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            widths = [b.measure(orientation, -1) for b in self.buttons]
            return max(w.minimum for w in widths), 2*max(w.natural for w in widths) + ACTION_GAP, -1, -1
        # Unconstrained height is the single row at natural width. Only
        # request stacked / wrapped height when given an actual width.
        if for_size < 0:
            size = max(b.measure(orientation, -1).minimum for b in self.buttons)
        else:
            stack, _, height = self._layout(for_size)
            size = height*2 + ACTION_GAP if stack else height
        return size, size, -1, -1

    def do_size_allocate(self, width, height, baseline):
        stack, cell, h = self._layout(width)
        for i, button in enumerate(self.buttons):
            bounds = Gdk.Rectangle()
            bounds.x = 0 if stack else i*(cell + ACTION_GAP)
            bounds.y = i*(h + ACTION_GAP) if stack else 0
            bounds.width = width - bounds.x if i else cell
            bounds.height = h
            button.size_allocate(bounds, -1)


class Caption(Gtk.Stack):
    """A homogeneous stack keeps every state at the same natural size."""

    def __init__(self, title, pending):
        super().__init__(accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self.timer = None
        for key, text in (("normal", title), ("done", _("Copied")), ("busy", _("Preparing…"))):
            if key == "busy" and not pending:
                continue
            # Centering a wrapping box lets GTK shrink it to the longest
            # word when two lines fit vertically. Fill the stack instead.
            row = Gtk.Box(spacing=ICON_GAP)
            if key == "done":
                row.set_halign(Gtk.Align.CENTER)
                row.append(Gtk.Image(icon_name="object-select-symbolic"))
            row.append(Gtk.Label(label=text, hexpand=True, wrap=True, justify=Gtk.Justification.CENTER))
            self.add_named(row, key)
        self.connect("unmap", lambda caption: caption.state("normal"))

    def state(self, key):
        if (key == "busy") != (self.get_visible_child_name() == "busy"):
            self.get_parent().update_state([Gtk.AccessibleState.BUSY], [key == "busy"])
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        self.set_visible_child_name(key)
        if key == "done":
            self.timer = GLib.timeout_add(1550, self._restore)

    def _restore(self):
        self.timer = None
        self.state("normal")


def copy_button(title, tooltip, description, pending=False):
    button = Adw.SplitButton(dropdown_tooltip=tooltip, height_request=ACTION_HEIGHT, css_classes=["primary"])
    caption = Caption(title, pending)
    button.set_child(caption)
    main = caption.get_parent()
    name(main, title)
    # Adw points the primary description at the whole group, including
    # the menu hint. Keep its native label and describe copying separately.
    main.reset_relation(Gtk.AccessibleRelation.DESCRIBED_BY)
    describe(main, description)
    name(button, title)
    arrow = button.get_last_child()
    name(arrow, tooltip)
    describe(arrow, _("Open menu"))

    def sensitivity(split, _):
        # GTK exposes the split group and its focusable children separately
        # over AT-SPI. Only the group inherits the explicit disabled state.
        menu = split.get_last_child()
        for part in (split.get_child().get_parent(), menu, menu.get_first_child()):
            part.update_state([Gtk.AccessibleState.DISABLED], [not split.get_sensitive()])

    button.connect("notify::sensitive", sensitivity)
    return button
