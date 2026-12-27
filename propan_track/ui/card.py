"""One lit surface, with a scrollable, selectable spread between native controls."""

from math import ceil

from gi.repository import Adw, Gdk, Gtk, Pango

from propan_track.localization import _
from propan_track.core.models import PlaybackState
from propan_track.ui.actions import describe, name
from propan_track.ui.geometry import (
    ACTION_WIDTH, CARD_SHARE, COMPACT, GROUP, INSET, PAGE_LIMIT, PAGE_PADDING, RELATED,
    WINDOW_MIN_HEIGHT, WINDOW_MIN_WIDTH,
)
from propan_track.ui.render import cover, cover_frame, cover_shadow, point, sound, wash

MIN_COVER = 96
SIDE_SHARE = .275
NARROW_COLUMN = round(CARD_SHARE * WINDOW_MIN_WIDTH) - INSET - MIN_COVER
MIN_COLUMN_LINES = 11.5  # Keep the 96 px cover at 440 px with 125% text.
MIN_TOP_COVER = 72
MIN_PORTRAIT_HEIGHT = 560
HEADLINE_STEPS = 128  # Seven bisections, about one pixel on a 500 px line.


def headline_attributes(step):
    # Interpolate all three metrics so the last step to regular type does
    # not suddenly change the weight or make the two lines shorter.
    fraction = step / HEADLINE_STEPS
    attrs = Pango.AttrList.from_string(f"weight {round(650 + 50*fraction)}")
    attrs.insert(Pango.attr_scale_new(1.40 + .42*fraction))
    if step < HEADLINE_STEPS:
        attrs.insert(Pango.attr_line_height_new(1.06 - .06*fraction))
    return attrs


def measure_headline(title, width, room):
    """Return the largest fitting type step and whether to balance a soft wrap."""
    layout = title.create_pango_layout(title.get_text())
    layout.set_width(width * Pango.SCALE)
    layout.set_wrap(title.get_wrap_mode())

    def fits(step):
        layout.set_attributes(headline_attributes(step))
        count = layout.get_line_count()
        return count == 1 or (count == 2 and layout.get_pixel_size()[1] <= room)

    if fits(HEADLINE_STEPS):
        return HEADLINE_STEPS, layout.is_wrapped()
    if not fits(0):
        return 0, False
    low, high = 0, HEADLINE_STEPS
    while low + 1 < high:
        mid = (low + high)//2
        if fits(mid):
            low = mid
        else:
            high = mid
    return low, False


def body_line(widget):
    return widget.get_pango_context().get_metrics(None, None).get_height() / Pango.SCALE


def side_gap(width, line):
    # Take the gap from the remainder so the cover and gap never grow
    # together on a one-pixel resize.
    remaining = width - round(width * SIDE_SHARE)
    return max(INSET, min(round(remaining / 17), round(2*line)))


def cover_slot(width, line, *, returning=False):
    # Prefer a generous column, but keep the smallest cover while the
    # text still has room. On large fonts wait for spare width to restore it.
    room = width - side_gap(width, line)
    minimum = round(MIN_COLUMN_LINES*line)
    slack = INSET if returning and minimum > NARROW_COLUMN else 0
    if room < MIN_COVER + minimum + slack:
        return 0
    return min(round(width*SIDE_SHARE), max(MIN_COVER, room - round(15*line)))


def header_shift(window_height, header_height):
    """Compensate for the flat header's bottom padding in compact windows,
    then smoothly blend to full-window centering by twice minimum height."""
    if not header_height:
        return 0
    share = min(1.0, max(0.0, (window_height - WINDOW_MIN_HEIGHT) / WINDOW_MIN_HEIGHT))
    return round(header_height * (0.25 + 0.75 * share))


def content_width(width, line):
    # Leave short/narrow cards alone. Bound the cover, gap and text together.
    return min(round(CARD_SHARE * width), round(72 * line))


class CardGroup(Gtk.Widget):
    """Center the visible card and both actions together, adapting to window height."""

    def __init__(self, page, spread):
        super().__init__(vexpand=True)
        self.page, self.spread, self.actions = page, spread, spread.actions
        page.set_parent(self)
        self.actions.set_parent(self)

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            page = self.page.measure(orientation, for_size)
            buttons = self.actions.measure(orientation, for_size)
            return (max(ceil(page.minimum / CARD_SHARE), buttons.minimum + 2*INSET),
                    max(ceil(page.natural / CARD_SHARE), buttons.natural + 2*INSET), -1, -1)
        width = content_width(for_size, body_line(self))
        page = self.page.measure(orientation, width)
        buttons = self.actions.measure(orientation, max(-1, for_size - 2*INSET))
        height = max(PAGE_LIMIT, round(10*body_line(self)))
        return page.minimum + buttons.minimum, max(page.minimum, height) + buttons.natural, -1, -1

    def do_size_allocate(self, full_width, height, baseline):
        line = body_line(self)
        width = content_width(full_width, line)
        panel = min(full_width - 2*INSET, max(ACTION_WIDTH, round(30*line), self.actions.row_width()))
        self.actions.fit(panel)
        actions = self.actions.measure(Gtk.Orientation.VERTICAL, panel).minimum
        minimum = self.page.measure(Gtk.Orientation.VERTICAL, width).minimum
        available = height - actions
        content = self.spread.fit(width, available)
        area = Gdk.Rectangle()
        area.width = width
        area.height = min(available, max(minimum, content + 2*INSET))
        area.x = (full_width - width + 1)//2
        # The viewport can be taller than a one-line card. Balance its
        # actual top padding against the margin below the last button,
        # blending from flat-header optical framing to full-window height.
        padding = max(0, (area.height - content)//2)
        free = available - area.height
        header = self.get_prev_sibling()
        header_h = header.get_height() if header else 0
        shift = header_shift(height + header_h, header_h)
        area.y = min(free, max(0, (free + INSET - padding - shift + 1)//2))
        self.page.size_allocate(area, -1)
        area.y, area.height = area.y + area.height, actions
        area.width, area.x = panel, (full_width - panel + 1)//2
        self.actions.size_allocate(area, -1)


class CardSurface(Gtk.Box):
    def __init__(self, spread):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.spread = spread
        self.dark_handler = spread.style.connect_object(
            "notify::dark", lambda widget, _: widget.queue_draw(), self)
        self.painted = lambda *_: None

    def detach(self):
        self.spread.style.disconnect(self.dark_handler)
        self.painted = lambda *_: None

    def do_snapshot(self, snapshot):
        spread = self.spread
        if spread.card and not spread.style.get_high_contrast():
            frame = None
            art = spread.art_bounds
            if art:
                # Paint outside the viewport so its edges cannot cut off the shadow.
                viewport = spread.get_parent()
                x, y = viewport.translate_coordinates(self, *art[:2])
                frame = cover_frame(spread.card.artwork, x, y, *art[2:], portrait=spread.portrait)
            wash(snapshot, self.get_width(), self.get_height(), spread.card.tone,
                 frame.bounds if frame else None, spread.style.get_dark(), roomy=spread.has_css_class("roomy"))
            if frame and spread.card.artwork:
                offset = viewport.get_vadjustment().get_value()
                if offset < PAGE_PADDING:
                    snapshot.save()
                    snapshot.translate(point(0, -offset))
                    cover_shadow(snapshot, frame, 1-offset/PAGE_PADDING)
                    snapshot.restore()
        Gtk.Box.do_snapshot(self, snapshot)
        if spread.card:
            self.painted(self.get_frame_clock().get_frame_counter(), spread.card)


class TrackLabel(Gtk.Label):
    """Only the actual line under the pointer starts a native selection."""

    def do_contains(self, x, y):
        if not self.get_selectable():
            return False
        # Keep the full allocation for wrapping. Pango knows the per-line
        # offsets, including centered lines and bidirectional text.
        left, top = self.get_layout_offsets()
        inside, _, _ = self.get_layout().xy_to_index(
            round((x - left) * Pango.SCALE), round((y - top) * Pango.SCALE))
        return inside


class Spread(Gtk.Widget):
    def __init__(self, actions):
        super().__init__(vexpand=True, hexpand=True, css_classes=["spread"],
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self.actions = actions
        self.block = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=COMPACT)
        self.block.set_parent(self)
        self.labels = []
        for style in ("track-artist", "track-title", "track-details"):
            label = TrackLabel(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0,
                               selectable=True, max_width_chars=1, css_classes=[style])
            self.labels.append(label)
            self.block.append(label)
        # Keep the first line next to the artist as the title gives up
        # space below it. Centering the glyphs would move them twice.
        self.labels[1].set_yalign(0)
        self.labels[1].set_vexpand(True)
        self.labels[-1].set_margin_top(RELATED - COMPACT)
        self.card = self.slot = None
        self.portrait = False
        self.text_width = 0
        self.wrap_limit = None
        self.side_x = 0
        self.page_height = self.side_limit = None
        self.cover_height = 0
        self.portrait_limit = 0
        self.portrait_art = None
        self.headline_step = None
        self.balance_title = False
        self.headline_metrics = None
        self.style = Adw.StyleManager.get_default()
        self.contrast_handler = self.style.connect_object(
            "notify::high-contrast", Spread._contrast, self)
        self._contrast()
        self.set_has_tooltip(True)
        self.tooltip_handler = self.connect("query-tooltip", self._tooltip)

    def detach(self):
        self.style.disconnect(self.contrast_handler)
        self.disconnect(self.tooltip_handler)
        self.block.unparent()

    def over_cover(self, x, y):
        bounds = self.art_bounds
        if not bounds or not self.card.usable:
            return False
        frame = cover_frame(self.card.artwork, *bounds, portrait=self.portrait)
        return frame.contains_point(point(x, y))

    def fit(self, width, page_height):
        """Fit the labels and return the visible height without shadow or halo."""
        # Enter portrait once the window is distinctly tall. Keep it until
        # the window is square so small diagonal reversals do not flip it.
        window = self.get_root()
        w, h = window.get_width(), window.get_height()
        line = body_line(self.actions)
        slot = cover_slot(width, line, returning=self.side_limit == 0)
        threshold = max(round(1.1*w) + RELATED, MIN_PORTRAIT_HEIGHT)
        tall = h > w if self.portrait else h >= threshold
        minimum = MIN_TOP_COVER if self.portrait else MIN_COVER
        portrait = tall and page_height >= minimum + 3*INSET + round(4*line) + GROUP
        # Keep one footprint for pending, square, wide and portrait covers.
        cap = round(15*line)
        limit = min(cap, max(MIN_TOP_COVER, max(slot, MIN_COVER) + h - threshold)) if portrait else 0
        if self.portrait_limit != limit:
            self.portrait_limit = limit
            self.queue_allocate()
        side_limit = max(MIN_COVER, min(slot, page_height - 2*INSET, cap)) if slot else 0
        # Commit the wrapping width only on a real allocation. On expansion
        # wait for a little spare room before pulling words up a line.
        budget = None
        if side_limit and not portrait:
            budget = self._side_budget(width, line, side_limit)
            if self.wrap_limit is not None:
                budget = min(budget, max(self.wrap_limit, budget - RELATED))
        current = (self.portrait, self.page_height, self.side_limit, self.wrap_limit)
        if current != (portrait, page_height, side_limit, budget):
            align = (self.portrait, bool(self.side_limit)) != (portrait, bool(side_limit))
            self.portrait, self.page_height, self.side_limit, self.wrap_limit = portrait, page_height, side_limit, budget
            if align:
                self._align_text()
            self.queue_resize()
        # Fit the actual label before the viewport measures and centers the
        # group. A later idle would paint one frame with the previous font.
        _, text_width, slot = self._columns(width)
        self._fit_headline(text_width)
        text = self.block.measure(Gtk.Orientation.VERTICAL, text_width).minimum
        self.cover_height = 0
        if self.portrait and self.card:
            room = min(page_height - text - 3*INSET, self.portrait_limit)
            if room >= MIN_TOP_COVER:
                self.cover_height = room - room % 2
                frame = cover_frame(self.card.artwork or self.card.artwork_pending, 0, 0, width - 2*PAGE_PADDING,
                                    self.cover_height, portrait=True)
                return text + INSET + ceil(frame.bounds.get_height())
        elif slot:
            self.cover_height = slot
            frame = cover_frame(self.card.artwork or self.card.artwork_pending, 0, 0, slot, slot)
            return max(text, ceil(frame.bounds.get_height()))
        return text

    def _align_text(self):
        centered = self.portrait or not self.side_limit
        for label in self.labels:
            label.set_xalign(.5 if centered else 0)
            label.set_justify(Gtk.Justification.CENTER if centered else Gtk.Justification.LEFT)

    def _contrast(self, *_):
        if self.style.get_high_contrast():
            self.add_css_class("high-contrast")
        else:
            self.remove_css_class("high-contrast")
        self.queue_draw()

    def _tooltip(self, widget, x, y, keyboard, tooltip):
        if not keyboard and self.over_cover(x, y):
            tooltip.set_text(self.art_description)
            return True
        return False

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    @staticmethod
    def _side_budget(width, line, limit):
        cap = min(round(width*SIDE_SHARE), limit)
        return max(NARROW_COLUMN, round(MIN_COLUMN_LINES*line), width - side_gap(width, line) - cap)

    def _columns(self, width):
        line = body_line(self.actions)
        slot = cover_slot(width, line)
        if self.side_limit is not None:
            slot = min(slot, self.side_limit)
        if self.portrait or not self.card:
            slot = 0
        left = slot + side_gap(width, line) if slot else 0
        tw = max(1, width - left)
        if slot:
            tw = min(tw, self._side_budget(width, line, self.side_limit or width), self.wrap_limit or width)
        return left, tw, slot

    def _layout(self, width):
        left, tw, slot = self._columns(width)
        th = self.block.measure(Gtk.Orientation.VERTICAL, tw).minimum
        # Avoid scrolling a final line just for padding on a short page.
        total = th + 2*COMPACT
        if self.page_height is not None and th <= self.page_height:
            total = min(total, self.page_height)
        return total, left, tw, th, slot

    def do_measure(self, orientation, for_size):
        minimum, natural, *_ = self.block.measure(Gtk.Orientation.HORIZONTAL, -1)
        # An unconstrained spread should accommodate the same row as its footer.
        preferred = max(self.actions.measure(Gtk.Orientation.HORIZONTAL, -1).natural, natural*2)
        if orientation == Gtk.Orientation.HORIZONTAL:
            return minimum, preferred, -1, -1
        total = self._layout(for_size if for_size >= 0 else preferred)[0]
        return total, total, -1, -1

    def _balanced_width(self, width, height):
        # At full size keep a two-line title balanced until it can fit on
        # one line. A moving lower bound would pull words up one at a time.
        # Keep the narrower search for compact paragraphs.
        if self.page_height is not None and height > self.page_height:
            return width
        if self.balance_title:
            low = max(1, width//2)
        else:
            low = width - min(width//10, round(2*body_line(self.actions)))
        if self.block.measure(Gtk.Orientation.VERTICAL, low).minimum == height:
            return low
        while low + 1 < width:
            mid = (low + width)//2
            if self.block.measure(Gtk.Orientation.VERTICAL, mid).minimum == height:
                width = mid
            else:
                low = mid
        return width

    def _line_width(self, width):
        # Measure the longest rendered line, including GTK's own wrapping
        # attributes. Keep the full wrapping budget for font selection.
        longest = 0
        for label in self.labels:
            if label.get_visible():
                layout = label.get_layout().copy()
                layout.set_width(width * Pango.SCALE)
                longest = max(longest, layout.get_pixel_size()[0])
        return min(longest, width)

    def do_size_allocate(self, width, height, baseline):
        _, left, tw, th, self.slot = self._layout(width)
        area = Gdk.Rectangle()
        area.width, area.height = tw, th
        area.x, area.y = left, (height-th)//2
        self.portrait_art = None
        self.text_width = tw
        if self.slot:
            tw = self._balanced_width(tw, th)
            visible = self._line_width(tw)
            # A fitted title can leave a pixel between type steps.
            # Keep that rounding remainder at the end of the line so it
            # cannot nudge the whole group against the direction of the drag.
            fitting = self.headline_step and self.headline_step < HEADLINE_STEPS
            if fitting and self.text_width - visible == 1:
                visible = self.text_width
            spare = width - left - visible
            # Leave the labels in place when a pending image replaces the disc.
            frame = cover_frame(self.card.artwork, 0, 0, self.slot, self.slot).bounds
            inset = 0 if self.card.artwork_pending else frame.get_x()
            pad = round(spare/2 - inset)
            area.x += pad
            area.width = min(tw, width - area.x)
            self.side_x = spare - pad - frame.get_x()
        if self.portrait and self.cover_height:
            room = self.cover_height
            top = (height - th - INSET - room)/2
            self.portrait_art = (PAGE_PADDING, top, width - 2*PAGE_PADDING, room)
            frame = cover_frame(self.card.artwork or self.card.artwork_pending, *self.portrait_art, portrait=True).bounds
            area.y = height - th - round(frame.get_y())
        self.block.size_allocate(area, -1)

    def _fit_headline(self, width):
        artist, title, details = self.labels
        if not self.card or not title.get_visible():
            self.headline_metrics = None
            self.balance_title = False
            step = None
        else:
            # GTK includes the details margin in its measurement. Each
            # visible neighbour also adds one gap in the vertical box.
            other = sum(label.measure(Gtk.Orientation.VERTICAL, width).minimum + COMPACT
                        for label in (artist, details) if label.get_visible())
            room = self.page_height - other
            if not self.card.usable:
                room -= 2*PAGE_PADDING
            metrics = width, room, title.get_text(), title.get_pango_context().get_serial()
            if metrics == self.headline_metrics:
                return
            self.headline_metrics = metrics
            step, self.balance_title = measure_headline(title, width, room)
        if self.headline_step != step:
            self.headline_step = step
            title.set_attributes(headline_attributes(step) if step is not None else None)

    @property
    def art_bounds(self):
        if self.portrait:
            return self.portrait_art
        if not self.slot:
            return None
        # Only paint depends on viewport height. A tall title still has
        # its cover on page one, even after resizing an overflowing page.
        width = self.slot
        page = self.get_parent().get_height()
        height = self.cover_height
        return self.side_x, (page-height)//2, width, height

    def display(self, card):
        previous = self.card
        self.card = card
        if previous == card:
            return
        values = card.track.display_lines
        if not card.usable:
            if card.status in (PlaybackState.NO_SOURCE, PlaybackState.STOPPED):
                values = ("", _("Nothing playing"), _("Play a track in a player or browser"))
            else:
                values = ("", _("No track details"), _("The player has not sent a title yet"))
        self._align_text()
        # Keep GtkLabel's native text and selection offsets. Identify the
        # fields separately, including a details line with only one value.
        track = card.track
        details = _("Album") if track.album_display else _("Duration")
        artist = _("Artists") if len(track.display_artists) > 1 else _("Artist")
        fields = (artist, _("Track title"), details) if card.usable else ("", "", "")
        for label, value, field in zip(self.labels, values, fields):
            label.set_selectable(card.usable)
            if label.get_text() != (value or ""):
                label.set_text(value or "")
            describe(label, field if value else "")
            label.set_visible(bool(value))
        self.art_description = (_("Loading cover art") if card.artwork_pending else
                                _("Cover art") if card.artwork else _("No cover art"))
        name(self, _("Track card") if card.usable else _("Source status"))
        describe(self, self.art_description if card.usable else "")
        if (not previous or previous.artwork is not card.artwork or
                previous.artwork_pending != card.artwork_pending or
                previous.usable != card.usable):
            self.queue_resize()
            self.queue_draw()
        elif previous.tone != card.tone:
            self.queue_draw()

    def do_snapshot(self, snapshot):
        if self.card is None:
            return
        bounds = self.art_bounds
        if bounds and not self.card.usable:
            frame = cover_frame(None, *bounds, portrait=self.portrait)
            sound(snapshot, frame, self.get_color(), self.style.get_high_contrast())
        elif bounds:
            cover(snapshot, self.card.artwork, *bounds, shadow=False, portrait=self.portrait)
        self.snapshot_child(self.block, snapshot)
