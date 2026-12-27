"""Shared lighting and cover treatment. Export is independent of widget geometry."""

from colorsys import hls_to_rgb
from dataclasses import dataclass
from functools import lru_cache
from threading import Thread

from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk, Pango, PangoCairo

from propan_track.core.cards import ArtworkKey, NEUTRAL
from propan_track.ui.geometry import CARD_SHARE

CARD_WIDTH, CARD_HEIGHT = 1600, 900
PNG_SCALE = 1.2  # Render the same layout directly at 1920 × 1080.

ARTIST = "#eef0fb"
TITLE = "#ffffff"
DETAILS = "#d6dae6"


def color(r, g, b, a=1):
    value = Gdk.RGBA()
    value.red, value.green, value.blue, value.alpha = r, g, b, a
    return value


def stops(*pairs):
    result = []
    for offset, rgba in pairs:
        stop = Gsk.ColorStop()
        stop.offset, stop.color = offset, rgba
        result.append(stop)
    return result


def point(x, y):
    return Graphene.Point().init(x, y)


def rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def rounded(bounds, radius):
    frame = Gsk.RoundedRect()
    frame.init_from_rect(bounds, radius)
    return frame


def _render_texture(s, bounds):
    renderer = Gsk.CairoRenderer.new()
    renderer.realize(None)
    try:
        return renderer.render_texture(s.to_node(), bounds)
    finally:
        renderer.unrealize()


def wash(s, width, height, tone, art_bounds, dark, *, roomy):
    """Translucent tint over the system window, fading before the controls."""
    hue, sat = tone
    bounds = rect(0, 0, width, height)

    def tint(light, alpha):
        return color(*hls_to_rgb(hue, light, sat), alpha)

    light = .32 if dark else .78
    strength = min(.19, .58 * art_bounds.get_width() / max(1, width)) if art_bounds else .055
    s.append_linear_gradient(bounds, point(0, 0), point(width, height),
                             stops((0, tint(light, strength)), (1, tint(light, 0))))
    if art_bounds:
        x, y = art_bounds.get_x(), art_bounds.get_y()
        w, h = art_bounds.get_width(), art_bounds.get_height()
        # Keep the light local even when a long title moves the cover off centre.
        center = point(x + w/2, y + h/2)
        rx, ry = w*1.12, h*1.18
        _, halo = bounds.intersection(rect(center.x-rx, center.y-ry, 2*rx, 2*ry))
        s.append_radial_gradient(halo, center, rx, ry, 0, 1,
                                 stops((0, tint(.52, .36)), (.6, tint(.52, .13)), (1, tint(.52, 0))))
    elif roomy:
        radius = min(width*.4, height*.65)
        rgb = hls_to_rgb(.62, .55, .46)
        s.append_radial_gradient(bounds, point(width/2, height*.47), radius, radius*.8, 0, 1,
                                 stops((0, color(*rgb, .11)), (1, color(*rgb, 0))))


def sound(s, frame, tint, contrast):
    """A quiet waveform in the same footprint as the vinyl placeholder."""
    center = frame.bounds.get_center()
    cx, cy = center.x, center.y
    edge = frame.bounds.get_width()
    if not contrast:
        s.push_rounded_clip(frame)
        s.append_color(color(tint.red, tint.green, tint.blue, .075), frame.bounds)
        s.pop()
        s.append_border(frame, [1]*4, [color(tint.red, tint.green, tint.blue, .12)]*4)
    size = min(edge*.54, 112)
    stroke = size*.088
    for i, height in enumerate((.19, .45, .79, .36, .64, .4, .17)):
        bar = rect(cx+(i-3)*size*.15-stroke/2, cy-height*size/2, stroke, height*size)
        s.push_rounded_clip(rounded(bar, stroke/2))
        s.append_color(tint, bar)
        s.pop()


def paper(s, width, height, tone, art_bounds, *, disc):
    bounds = rect(0, 0, width, height)
    hue, sat = tone
    if not (0 <= hue <= 1 and 0 <= sat <= .54):
        hue, sat = NEUTRAL

    if disc:
        # Keep the text on a quiet background and light the vinyl as in the window.
        s.append_linear_gradient(bounds, point(0, 0), point(width, 0),
                                 stops((0, color(*hls_to_rgb(hue, .20, .17))),
                                       (1, color(.095, .098, .12))))
        frame = cover_frame(None, *art_bounds)
        wash(s, width, height, (hue, sat), frame.bounds, dark=True, roomy=False)
        return

    def ink(light, shift=0, alpha=1):
        return color(*hls_to_rgb((hue+shift) % 1, light, sat), alpha)

    s.append_linear_gradient(bounds, point(0, 0), point(width, 0),
                             stops((0, ink(.29)), (.58, ink(.16, -.036)), (1, ink(.105, -.08))))
    x, y, w, h = art_bounds
    origin = point(x+w*.36, y+h*.38)
    s.append_radial_gradient(bounds, origin, w*.87, max(h*.94, w*.72), 0, 1,
                             stops((0, ink(.59, .028, .88)),
                                   (1, ink(.25, 0, 0))))


@lru_cache(maxsize=2)
def texture(pixbuf):
    return Gdk.Texture.new_for_pixbuf(pixbuf)


def cover_frame(artwork, x, y, width, height, *, portrait=False):
    """Use the same fitted outline for painting and pointer hit testing."""
    if not artwork:
        radius = min(width, height)*.31
        cx, cy = x + width/2, y + height/2
        if portrait:
            # Half-pixel centers leave a fine seam across the enlarged shadow.
            radius = round(min(width, height)*.41)
            cx, cy = round(cx), round(cy)
        return rounded(rect(cx-radius, cy-radius, 2*radius, 2*radius), radius)
    edge = min(width, height)
    return rounded(rect(x+(width-edge)/2, y+(height-edge)/2, edge, edge), edge*.065)


def cover_shadow(s, frame, opacity=1):
    edge = min(frame.bounds.get_width(), frame.bounds.get_height())
    s.append_outset_shadow(frame, color(0, 0, 0, .26*opacity), 0, edge*.03, 0, edge*.10)


def cover(s, artwork, x, y, width, height, *, shadow=True, portrait=False):
    frame = cover_frame(artwork, x, y, width, height, portrait=portrait)
    bounds = frame.bounds
    edge = min(bounds.get_width(), bounds.get_height())
    if not artwork:
        disc(s, bounds.get_x(), bounds.get_y(), edge)
        return
    image = texture(artwork.preview)
    if shadow:
        cover_shadow(s, frame)
    s.push_rounded_clip(frame)
    if artwork.backdrop:
        s.append_texture(texture(artwork.backdrop), bounds)
        s.append_color(color(.04, .04, .06, .38), bounds)
    scale = edge / max(image.get_width(), image.get_height())
    w, h = image.get_width()*scale, image.get_height()*scale
    s.append_texture(image, rect(x+(width-w)/2, y+(height-h)/2, w, h))
    s.pop()
    s.append_border(frame, [max(1, edge*.003)]*4, [color(1, 1, 1, .19)]*4)


def disc(s, x, y, edge):
    """A still, unlabelled vinyl pressing for sessions without artwork."""
    cx, cy = x+edge/2, y+edge/2

    def circle(d):
        return rounded(rect(cx-d/2, cy-d/2, d, d), d/2)

    frame = circle(edge)
    s.append_outset_shadow(frame, color(0, 0, 0, .45), 0, edge*.04, 0, edge*.09)
    s.push_rounded_clip(frame)
    dark, sheen = color(.055, .063, .09), color(.175, .19, .235)
    s.append_conic_gradient(rect(x, y, edge, edge), point(cx, cy), -35, stops(
        (0, sheen), (.095, dark), (.39, dark), (.5, sheen), (.61, dark), (.905, dark), (1, sheen)))
    for n in (39, 48, 52, 67, 70, 84, 89, 96):
        s.append_border(circle(edge*n/100), [edge*.004]*4, [color(.9, .93, 1, .085)]*4)
    for size, tint in ((.31, color(.8, .76, .72)), (.035, dark)):
        label = circle(edge*size)
        s.push_rounded_clip(label)
        s.append_color(tint, label.bounds)
        s.pop()
    s.pop()


@dataclass(frozen=True)
class Output:
    image: Gdk.Texture
    png: GLib.Bytes
    abbreviated: bool


def typography(track, width, font_name, budget):
    context = PangoCairo.FontMap.get_default().create_context()
    family = Pango.FontDescription.from_string(font_name)
    original = track.display_lines
    values = tuple(" ".join(value[:4096].splitlines()) if value else "" for value in original)
    truncated = any(value and len(value) > 4096 for value in original)
    artist_style = Pango.AttrList.from_string("weight 550")
    complete = None
    for size in (128, 110, 102, 94, 82, 72, 64, 56, 50, 44):
        rows = []
        height = 0
        abbreviated = truncated
        # Reserve display type for a single short line. Use a calmer
        # weight and more leading as the title becomes a paragraph.
        headline = Pango.AttrList.from_string("weight 700" if size >= 82 else "weight 650")
        artist = min(68, max(39, size*.65)) if track.title else size
        for value, attrs, px, gap, limit, tint in zip(
            values, (artist_style, headline, None),
            (artist, size, 48 if size >= 94 else 40), (0, 14, 30), (3, 7, 2), (ARTIST, TITLE, DETAILS)
        ):
            if not value:
                continue
            font = family.copy()
            font.set_absolute_size(px*Pango.SCALE)
            layout = Pango.Layout.new(context)
            layout.set_font_description(font)
            layout.set_width(width*Pango.SCALE)
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            if size <= 72:
                layout.set_spacing(4*Pango.SCALE)
            layout.set_single_paragraph_mode(True)
            layout.set_text(value, -1)
            layout.set_attributes(attrs)
            if size == 44:
                layout.set_ellipsize(Pango.EllipsizeMode.END)
                layout.set_height(-limit)
            if rows:
                height += gap
            foreground = Gdk.RGBA()
            foreground.parse(tint)
            rows.append((layout, height, foreground))
            height += layout.get_pixel_size()[1]
            abbreviated |= layout.is_ellipsized()
        if size > 94 and any(layout.get_line_count() > 1 for layout, _, _ in rows):
            continue
        if size > 72 and any(layout.get_line_count() > 2 for layout, _, _ in rows):
            continue
        # The tighter art/text balance is optional. Don't trade complete
        # metadata for it when a full layout fits the export's safe area.
        if not abbreviated and height <= 746:
            complete = rows, height, False
        if height <= budget:
            break
    return complete if abbreviated and complete else (rows, height, abbreviated)


def arrange(track, artwork, font_name):
    width = round(CARD_WIDTH * CARD_SHARE)
    # A square cover and its gap take half the content width (45% + 5%).
    gap = round(width*.05)
    normal = round(width*.45) if artwork else 440
    compact = max(1, round(normal*.81)) if artwork else 300
    for span, budget in ((normal, 746), (compact, 520 if artwork else 650)):
        frame = cover_frame(artwork, 0, 0, span, span).bounds
        left = round(frame.get_width()) + gap
        column = width - left
        rows, total, abbreviated = typography(track, column, font_name, budget)
        if total <= 540 and all(row.get_line_count() < 4 for row, _, _ in rows):
            break
    # As in Spread, center the visible pair, including the smaller vinyl disc.
    longest = max((layout.get_pixel_size()[0] for layout, _, _ in rows), default=0)
    x = (CARD_WIDTH - left - longest) // 2
    art_bounds = x-frame.get_x(), (CARD_HEIGHT-span)/2, span, span
    return art_bounds, x + left, rows, total, abbreviated


@lru_cache(maxsize=1)
def compose(track, artwork, tone, font_name):
    s = Gtk.Snapshot()
    bounds = rect(0, 0, CARD_WIDTH*PNG_SCALE, CARD_HEIGHT*PNG_SCALE)
    s.scale(PNG_SCALE, PNG_SCALE)
    # Keep the soft edge inside the transparent 16:9 canvas.
    frame = rounded(rect(24, 24, CARD_WIDTH-48, CARD_HEIGHT-48), 66)
    s.append_outset_shadow(frame, color(0, 0, 0, .22), 0, 5, 0, 14)
    s.push_rounded_clip(frame)
    art_bounds, left, rows, height, abbreviated = arrange(track, artwork, font_name)
    paper(s, CARD_WIDTH, CARD_HEIGHT, tone, art_bounds, disc=not artwork)
    cover(s, artwork, *art_bounds)
    for layout, top, foreground in rows:
        s.save()
        s.translate(point(left, (CARD_HEIGHT-height)/2+top))
        s.append_layout(layout, foreground)
        s.restore()
    s.pop()
    s.append_border(frame, [2]*4, [color(1, 1, 1, .13)]*4)
    return _render_texture(s, bounds), abbreviated


class Encoder:
    """Render on GTK after feedback can paint. Encode only the immutable texture off-thread."""

    def __init__(self, window):
        self.window = window
        self.last = None
        self.key = None
        self.paint = self.fallback = self.idle = None
        self.stopped = False

    def stop(self):
        self.stopped = True
        self.window = self.last = self.key = None
        if self.paint:
            clock, handler = self.paint
            clock.disconnect(handler)
            self.paint = None
        if self.fallback:
            GLib.source_remove(self.fallback)
            self.fallback = None
        if self.idle:
            GLib.source_remove(self.idle)
            self.idle = None

    def key_for(self, card):
        # Capture before queuing. The font can change before the next paint.
        return (*card.image_key, self.window.get_settings().props.gtk_font_name)

    def prepare(self, key, callback):
        # Keep the full action snapshot in the queue. Only rendered fields
        # affect the reusable bytes, together with artwork, tone and font.
        cache_key = key if isinstance(key, ArtworkKey) else (key[0].display_lines, *key[1:])
        if self.key == cache_key:
            callback(self.last)
            return

        def render():
            self.idle = None
            if self.stopped or self.window.cancel.is_cancelled():
                return
            try:
                if isinstance(key, ArtworkKey):
                    image, short = Gdk.Texture.new_for_pixbuf(key.artwork.pixbuf), False
                else:
                    image, short = compose(*key)

                def encode():
                    png = None
                    try:
                        png = image.save_to_png_bytes()
                    except (GLib.Error, OSError, RuntimeError):
                        pass  # Report a failed preparation on the owning thread.
                    finally:
                        GLib.idle_add(finish, Output(image, png, short) if png else None)

                # Let a running serialization finish even if app.run returns.
                Thread(target=encode, name="png", daemon=False).start()
            except (GLib.Error, OSError, RuntimeError, ValueError):
                callback(None)
            except Exception:
                callback(None)
                raise

        def finish(output):
            if not self.stopped and not self.window.cancel.is_cancelled():
                if output:
                    self.last, self.key = output, cache_key
                callback(output)

        # Let the pending caption paint before starting synchronous GSK work.
        # An unmapped window may stop receiving frame callbacks.
        clock = self.window.get_frame_clock()
        if not clock or not self.window.get_mapped():
            self.idle = GLib.idle_add(render)
            return

        def schedule(*args):
            clock.disconnect(self.paint[1])
            self.paint = None
            if args:
                GLib.source_remove(self.fallback)
            self.fallback = None
            if not self.stopped and not self.window.cancel.is_cancelled():
                self.idle = GLib.idle_add(render)

        self.paint = clock, clock.connect("after-paint", schedule)
        self.fallback = GLib.timeout_add(90, schedule)
        self.window.queue_draw()
