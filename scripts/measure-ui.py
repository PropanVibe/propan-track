#!/usr/bin/env python3
"""Native smoke tests for the disposable displays created by the test scripts."""

import argparse
from dataclasses import replace
import gc
import os
import weakref
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

if not __debug__:
    raise SystemExit("Use check.sh gui or check-scale.sh without Python optimization")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--locale", action="store_true", help="Check localized geometry and native menus")
parser.add_argument("--scale", type=float, help="Check the specified Wayland surface scale only")
parser.add_argument("--composition", action="store_true", help="Only the independent composition contract")
parser.add_argument("--about-copy", action="store_true", help="Only native About clipboard and focus checks")
parser.add_argument("--input", action="store_true", help="Only real native capture and shortcut input")
args = parser.parse_args()
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["GTK_A11Y"] = "test"
# Isolate the PNG handler even when invoked directly. GLib caches XDG paths.
profile = tempfile.TemporaryDirectory()
os.environ["XDG_DATA_HOME"] = os.environ["XDG_CONFIG_HOME"] = profile.name
os.environ["GDK_DEBUG"] = "no-portals"  # FileLauncher must use this process's MIME profile.

from tests.locale_labels import CARD, COPY
from tests.native import native_controller, pixels, require_test_display, settle, until

require_test_display()

from propan_track.ui.window import MainWindow
from propan_track.ui.geometry import (
    ACTION_GAP, ACTION_HEIGHT, ACTION_WIDTH, COMPACT, DIALOG_WIDTH, FIELD_GAP, FOOTER_GAP, GROUP, ICON_GAP, INSET,
    PAGE_PADDING, RELATED,
)
from propan_track import APP_ID, APP_NAME, __version__
from propan_track.ui import card, dialogs, render
from tests.gui_outputs import check_export, check_lighting, check_save
from tests.gui_about import check_signature
from tests.gui_composition import check_composition_contract, expected_center
from propan_track.core.models import TrackSnapshot, PlaybackState
from gi.repository import Adw, Gdk, Gio, Gtk


UNION = "Первый пробный проект | Как устроена звуковая волна | Новые записи для примера"
POISON = '[DEMO] Dark Wave Test "Signal" (Prod. SAMPLE) | Long Form Instrumental'
LAYOVER = '(DEMO) BLUE WAVE TEST 2024 " EXAMPLE " | LONG WAVE TEST 2024'
TRY_ME = '(DEMO) Wave Test Mix x Sound Test Mix " TRY IT " | Club Test Mix | Free Form Test 2022'


def bounds(widget, parent):
    ok, area = widget.compute_bounds(parent)
    assert ok
    return area


def bottom(box):
    return box.get_y() + box.get_height()


def inset(widget, parent):
    box = bounds(widget, parent)
    assert abs(box.get_x() - INSET) <= 1
    assert abs(parent.get_width() - box.get_x() - box.get_width() - INSET) <= 1
    return box


def check_card_geometry(window):
    if window.brand.get_mapped():
        assert not window.brand.get_layout().is_ellipsized()
        title = bounds(window.brand, window)
        assert abs(title.get_center().x - window.get_width()/2) <= 1
        assert not title.intersection(bounds(window.source_area, window))[0]
    left, right = [bounds(b, window) for b in window.actions.buttons]
    page = bounds(window.scroll, window)
    panel = bounds(window.actions, window)
    assert left.get_x() == panel.get_x() >= INSET
    assert right.get_x() + right.get_width() == panel.get_x() + panel.get_width()
    assert abs(2*panel.get_x() + panel.get_width() - window.get_width()) <= 1
    if window.get_width() - 2*INSET <= ACTION_WIDTH:
        inset(window.actions, window)
    cap = round(72 * card.body_line(window.actions))
    assert abs(page.get_width() - min(.85*window.get_width(), cap)) <= .5
    assert window.spread.get_width() == page.get_width()
    assert abs(2*page.get_x() + page.get_width() - window.get_width()) <= 1
    gap = left.get_y() - bottom(page) - (FOOTER_GAP - PAGE_PADDING)
    assert gap == 0
    spare = panel.get_width() - window.actions.row_width()
    assert left.get_height() == right.get_height() >= ACTION_HEIGHT
    if window.get_settings().props.gtk_xft_dpi <= 98304:
        assert left.get_height() == ACTION_HEIGHT + window.type_step
    row = left.get_y() == right.get_y()
    if not 0 <= spare < INSET:
        assert row == (spare >= 0)
    if row:
        assert right.get_x() - left.get_x() - left.get_width() == ACTION_GAP
        for button in window.actions.buttons:
            assert button.get_width() >= button.measure(Gtk.Orientation.HORIZONTAL, -1).natural
        if panel.get_width() >= window.actions.measure(Gtk.Orientation.HORIZONTAL, -1).natural:
            assert abs(left.get_width() - right.get_width()) <= 1
    else:
        assert right.get_y() - bottom(left) == ACTION_GAP
        assert left.get_width() == right.get_width() == panel.get_width()
    captions = [b.get_child() for b in window.actions.buttons]
    if all(c.get_visible_child_name() == "normal" for c in captions):
        labels = [c.get_visible_child().get_last_child() for c in captions]
        assert [l.get_text() for l in labels] == [COPY, CARD]
        if window.get_width() >= 440:
            assert all(l.get_layout().get_line_count() == 1 for l in labels)
        for label in labels:
            width, height = label.get_layout().get_pixel_size()
            assert width <= label.get_width()+1 and height <= label.get_height()+1
    for button in window.actions.buttons:
        for part in (button.get_child().get_parent(), button.get_last_child()):
            assert bounds(part, button).get_height() == left.get_height()
    spread = window.spread
    block = bounds(spread.block, spread)
    assert 0 <= block.get_x() and block.get_x() + block.get_width() <= spread.get_width()
    # Compare visible edges, not the empty space after a short Pango line.
    extents = []
    for label in spread.labels:
        if label.get_mapped():
            logical = label.get_layout().get_pixel_extents()[1]
            x = bounds(label, window).get_x() + label.get_layout_offsets()[0] + logical.x
            extents.append((x, x + logical.width))
    if spread.art_bounds:
        frame = render.cover_frame(window.shown.artwork, *spread.art_bounds, portrait=spread.portrait).bounds
        x = page.get_x() + frame.get_x()
        extents.append((x, x + frame.get_width()))
        assert spread.over_cover(frame.get_center().x, frame.get_center().y) == window.shown.usable
    first = min(start for start, end in extents)
    last = max(end for start, end in extents)
    assert abs(first + last - window.get_width()) <= 2, (first, last, window.get_width())
    assert first >= page.get_x()-1 and last <= page.get_x()+page.get_width()+1
    if spread.get_height() == page.get_height():
        top = frame.get_y() if spread.portrait and spread.art_bounds else block.get_y()
        assert abs(top + bottom(block) - page.get_height()) <= 1
        if spread.art_bounds:
            # While loading, center the reserved square around the temporary disc.
            reserved = window.shown.artwork_pending and not spread.portrait
            top = min(top, spread.art_bounds[1] if reserved else frame.get_y())
        header = window.get_height() - window.actions.get_parent().get_height()
        top_inset = header - card.header_shift(window.get_height(), header)
        above = page.get_y() + top - top_inset
        below = window.get_height() - bottom(right)
        if page.get_height() + panel.get_height() + INSET + FOOTER_GAP - PAGE_PADDING < window.get_height() - header:
            if page.get_y() > header:
                assert abs(above - below) <= 2, (above, below, window.get_width(), window.get_height())
            else:
                assert page.get_y() == header and above >= below - 2, (above, below, window.get_width(), window.get_height())
    if all(label.get_mapped() for label in spread.labels):
        artist, title, details = [bounds(label, spread) for label in spread.labels]
        assert title.get_y() - bottom(artist) == COMPACT
        assert details.get_y() - bottom(title) == RELATED
    if spread.portrait:
        assert block.get_x() == 0 and all(l.get_xalign() == .5 for l in spread.labels)
        if spread.art_bounds:
            assert abs(frame.get_center().x - page.get_width()/2) <= 1
            assert frame.get_y() >= INSET
            assert block.get_y() - bottom(frame) >= INSET - 1
            assert not spread.over_cover(0, frame.get_center().y)
            assert left.get_y() - bottom(bounds(spread.block, window)) >= INSET + FOOTER_GAP - PAGE_PADDING
        return
    if not spread.slot:
        assert spread.art_bounds is None and block.get_x() == 0
        assert all(label.get_xalign() == .5 for label in spread.labels)
        return
    # Only the disc occupies part of its reserved square.
    x, y, width, height = spread.art_bounds
    assert 96 <= height == width <= round(.275 * spread.get_width())
    assert frame.get_height() <= page.get_height() - 2*INSET + 1
    assert frame.get_y() >= INSET - 1 and abs(2*y + height - page.get_height()) <= 1
    gap = block.get_x() - frame.get_x() - frame.get_width()
    line = card.body_line(window.actions)
    assert width <= max(96, round(15*line))
    if not window.shown.artwork_pending:
        assert abs(gap - card.side_gap(spread.get_width(), line)) <= 1.01, (gap, line, width)
    art = window.shown.artwork
    assert abs(frame.get_center().x - (x + width/2)) <= 1
    assert abs(frame.get_center().y - page.get_height()/2) <= 1
    if art:
        assert frame.get_width() == frame.get_height() == width
    else:
        assert abs(frame.get_width() - .62*min(width, height)) <= 1


def stable_view(window, controller, art):
    def geometry():
        buttons = []
        for button in window.actions.buttons:
            box = bounds(button, window)
            buttons.append((box.get_x(), box.get_y(), box.get_width(), box.get_height()))
        return buttons, window.scroll.get_width(), window.scroll.get_height()

    def show(track, player="Плеер"):
        controller.update("one", player, PlaybackState.PLAYING, track)
        settle(90)
        assert geometry()[1] == expected[1]
        check_card_geometry(window)

    # Start from a non-scrolling card even after the previous overflow test.
    controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="Рассвет"))
    settle(90)
    expected = geometry()
    check_card_geometry(window)
    text_width = window.spread.text_width
    assert window.spread.get_height() == window.scroll.get_height()
    assert window.brand.get_mapped() and window.brand.get_label() == window.get_title() == "Propan Track"
    assert not bounds(window.brand, window).intersection(bounds(window.static_source, window))[0]
    static = bounds(window.static_source, window)
    controller.update("other", "Браузер", PlaybackState.PAUSED, TrackSnapshot(title="Пауза"))
    settle(90)
    assert window.sources.get_mapped() and static.equal(bounds(window.source, window))
    arrow = bounds(window.source.get_next_sibling(), window)
    assert arrow.get_x() - static.get_x() - static.get_width() == ICON_GAP
    controller.remove("other")
    settle(90)
    assert static.equal(bounds(window.static_source, window)) and geometry() == expected
    window.activate_action("win.hold", None)
    settle(90)
    assert window.back.get_mapped() and not window.brand.get_mapped() and geometry() == expected
    assert window._escape(None, Gdk.KEY_Escape, 0, 0)
    settle(90)
    assert not window.shown.held and geometry() == expected
    show(TrackSnapshot())
    assert window.spread.art_bounds and window.spread.text_width == text_width
    assert window.spread.labels[1].get_text() == "Нет сведений о треке"
    assert not window.text.get_sensitive()
    window.menu.popup()
    settle()
    show(TrackSnapshot(title="Ветер", artists=("Маяк",), album="Берег"))
    assert window.menu.get_popover().get_visible()
    assert window.shown.track.title == "Ветер" and window.text.get_sensitive()
    window.menu.popdown()
    settle()
    for album, duration, expected_text in (
        ("Ветер", None, ""), ("ВЕТЕР", 205_000_000, "3:25"), ("Берег", None, "Берег"),
        ("Берег", 205_000_000, "Берег"), ("  ", 205_000_000, "3:25"), (None, 0, "")
    ):
        show(TrackSnapshot(title="МАЯК  —  Ветер", artists=("Маяк", "маяк"), album=album, duration_us=duration))
        assert [label.get_text() for label in window.spread.labels[:2]] == ["Маяк", "Ветер"]
        details = window.spread.labels[-1]
        assert details.get_text() == expected_text and details.get_mapped() == bool(expected_text)
    show(TrackSnapshot(title="МАЯК,  маяк, Café – Ветер\t(Live)", artists=("Маяк", "МАЯК", "Café"),
                       album="ВЕТЕР (LIVE)", duration_us=205_000_000))
    assert [label.get_text() for label in window.spread.labels] == ["Маяк, Café", "Ветер (Live)", "3:25"]
    for title, artist in ((POISON, "SAMPLE"), (UNION, "Audio Test Lab")):
        for duration in (None, 192000000):
            show(TrackSnapshot(title=title, artists=(artist,), duration_us=duration), "Chrome")
            assert window.spread.text_width == text_width
            assert window.spread.get_height() == window.scroll.get_height()
            assert window.spread.labels[1].get_text() == title
    # Delay the main-loop delivery until the pending allocation has painted.
    request = controller.art.request
    deliveries = []

    def defer(uri, callback, **options):
        return request(uri, lambda gen, result: deliveries.append(lambda: callback(gen, result)), **options)

    with patch.object(controller.art, "request", defer):
        for index, (title, width, height) in enumerate(((LAYOVER, 90, 90), (TRY_ME, 160, 90),
                                                        (LAYOVER, 60, 90), (TRY_ME, 0, 0),
                                                        (LAYOVER, 120, 90), (TRY_ME, 240, 180))):
            seconds = 170 if title == LAYOVER else 144
            if width:
                image = pixels(width, height)
                if width == 240:
                    image = pixels(320, 180, 0x284239FF)
                    image.new_subpixbuf(40, 0, width, height).fill(0x025194FF)
                image.savev(str(art), "png", [], [])
            else:
                art.write_bytes(b"invalid")
            show(TrackSnapshot(title=title, artists=("Mix Tests",), duration_us=seconds*1000000,
                               artwork_uri=art.as_uri()))
            assert window.shown.artwork_pending and not window.shown.artwork
            assert window.spread.get_height() == window.scroll.get_height()
            labels = window.spread.labels
            assert [l.get_text() for l in labels] == ["Mix Tests", title, "2:50" if index%2 == 0 else "2:24"]
            layout = [bounds(label, window) for label in labels]
            pending = geometry()
            assert all(0 <= bounds(l, window.scroll).get_y() <= window.scroll.get_height()-l.get_height()
                       for l in labels)
            until(lambda: deliveries)
            deliveries.pop()()
            settle(90)
            assert not window.shown.artwork_pending and bool(window.shown.artwork) == bool(width)
            check_card_geometry(window)
            if width:
                assert geometry() == pending
            spread = window.spread
            assert spread.text_width == text_width
            x, y, w, h = spread.art_bounds
            assert spread.over_cover(x+w/2, y+h/2)
            if width:
                assert spread.over_cover(x+w/2, y+1) and spread.over_cover(x+1, y+h/2)
                assert not spread.over_cover(x, y)
            for box, label in zip(layout, labels):
                current = bounds(label, window)
                assert box.size.equal(current.size)
                if width:
                    assert box.get_x() == current.get_x() and abs(box.get_y() - current.get_y()) <= 1
                else:
                    # A failed read leaves the smaller, centred vinyl.
                    assert abs(box.get_x() - current.get_x() - .19*w) <= 1
    # Overflow uses the full viewport, scrolling leaves the buttons fixed.
    controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(
        title="Очень длинное название без обложки " * 25, artists=("Маяк",), album="Альбом"))
    settle(90)
    check_card_geometry(window)
    assert geometry()[1] == expected[1] and window.scroll.get_height() >= expected[2]
    expected = geometry()
    assert window.spread.get_height() > window.scroll.get_height()
    title = window.spread.labels[1]
    title.grab_focus()
    settle()
    assert abs(bounds(title, window.scroll).get_y()) <= 1
    window.spread.labels[-1].grab_focus()
    settle()
    assert window.scroll.get_vadjustment().get_value() > 0 and geometry() == expected
    window.menu.grab_focus()
    print("Stable buttons during scrolling", expected, "text width", text_width)


def check_expanded(window, controller, art):
    style = Adw.StyleManager.get_default()
    scheme = style.get_color_scheme()
    pixels(90, 90).savev(str(art), "png", [], [])
    controller.update("one", "Плеер", PlaybackState.PLAYING,
                      TrackSnapshot(title="Рассвет", artists=("Маяк",), artwork_uri=art.as_uri()))
    until(lambda: window.shown.artwork)
    exports = []
    for theme in (Adw.ColorScheme.FORCE_LIGHT, Adw.ColorScheme.FORCE_DARK):
        style.set_color_scheme(theme)
        settle()
        assert style.get_dark() == (theme == Adw.ColorScheme.FORCE_DARK)
        check_card_geometry(window)
        key = window.outputs.encoder.key_for(window.shown)
        exports.append(render.compose.__wrapped__(*key)[0].save_to_png_bytes())
    assert exports[0].equal(exports[1])
    title = window.spread.labels[1]
    # Small size increments can have the same rounded line height.
    normal = title.get_pango_context().get_font_description().get_size()
    arrow = window.image.get_last_child().get_width()
    for expand, active, restore in ((window.maximize, window.is_maximized, window.unmaximize),
                                    (window.fullscreen, window.is_fullscreen, window.unfullscreen)):
        expand()
        until(active)
        settle()
        check_card_geometry(window)
        sp = Adw.LengthUnit.to_px(Adw.LengthUnit.SP, 1, window.get_settings())
        if window.get_width() >= 1700*sp and window.get_height() >= 920*sp:
            assert window.type_step == 10
        if window.get_width() >= 1500*sp:
            assert window.actions.get_width() < .75*window.scroll.get_width()
        if window.get_width() >= 960*sp and window.get_height() >= 480*sp:
            assert title.get_pango_context().get_font_description().get_size() > normal
        page = bounds(window.scroll, window)
        last = bounds(window.image, window)
        cover = render.cover_frame(window.shown.artwork, *window.spread.art_bounds).bounds
        expected = expected_center(window.get_height(), window.get_content().get_first_child().get_height())
        assert abs(bounds(window.scroll, window).get_y() + cover.get_y()
                   + bottom(last) - 2*expected) <= 2
        assert window.actions.get_width() <= round(ACTION_WIDTH*sp)
        assert window.text.get_height() == ACTION_HEIGHT + window.type_step
        assert window.image.get_last_child().get_width() == arrow + window.type_step
        print("Expanded", window.get_width(), window.get_height(), "viewport", page.get_width(), page.get_height())
        original = controller.card.track
        long = " ".join(["Дорога к морю"] * 40)
        controller.update("one", "Плеер", PlaybackState.PLAYING, replace(original, title=long))
        until(lambda: title.get_text() == long and window.shown.artwork)
        settle()
        check_card_geometry(window)
        assert not title.get_layout().is_ellipsized() and title.get_selectable()
        assert title.get_layout().get_line_count() > 2
        assert title.get_layout().get_pixel_size()[0] <= 72 * card.body_line(window.actions)
        controller.update("one", "Плеер", PlaybackState.PLAYING, original)
        until(lambda: window.shown.artwork and title.get_text() == original.title)
        restore()
        until(lambda: not active() and (window.get_width(), window.get_height()) == (660, 400))
        settle()
        check_card_geometry(window)
        assert title.get_pango_context().get_font_description().get_size() == normal
    style.set_color_scheme(scheme)


def check_editor(window, title, art):
    c = window.controller
    value = title + "\nКафе́ 🎵 漢字" * 40
    for apply in (False, True):
        window.activate_action("win.edit", None)
        # A cold frame can outlast the timeout. Wait for the mapped editor
        # to paint and return to the loop before simulating input or close.
        dialog = window.get_visible_dialog()
        frames = []

        def tick(widget, clock):
            frames.append(clock.get_frame_counter())
            return len(frames) < 2

        dialog.add_tick_callback(tick)
        until(lambda: len(frames) == 2)
        settle(60)
        editor = window.get_focus()
        assert isinstance(editor, Gtk.TextView) and not editor.get_accepts_tab()
        assert Gtk.test_accessible_has_property(editor, Gtk.AccessibleProperty.LABEL)
        buf = editor.get_buffer()
        assert buf.get_text(*buf.get_bounds(), True) == title
        view = dialog.get_child()
        scroll = view.get_content()
        column = scroll.get_child().get_child()
        group, hint = column
        rows = [w for w in children(group) if isinstance(w, Adw.PreferencesRow)]
        assert [row.get_title() for row in rows] == ["Название", "Исполнитель", "Альбом"]
        first, *entries = rows
        assert editor.is_ancestor(first) and first.has_css_class("focused")
        assert all(isinstance(entry, Adw.EntryRow) for entry in entries)
        assert entries[0].get_text() == ", ".join(c.card.track.artists)
        assert entries[1].get_text() == (c.card.track.album or "")
        area = editor.get_ancestor(Gtk.ScrolledWindow)
        button = next(w for w in children(dialog) if isinstance(w, Gtk.Button)
                      and w.get_label() == "Применить")
        assert not button.get_sensitive()
        boxes = [inset(row, view) for row in rows]
        for above, below in zip(boxes, boxes[1:]):
            assert bottom(above) == below.get_y()
        assert inset(hint, view).get_y() - bottom(inset(group, view)) == FIELD_GAP
        if title == "Ветер":
            assert abs(boxes[0].get_height() - boxes[1].get_height()) <= 1
        submit = inset(button, view)
        assert view.get_height() - bottom(submit) == INSET
        assert submit.get_y() - bottom(bounds(scroll, view)) == RELATED
        assert submit.get_height() == ACTION_HEIGHT
        adj = scroll.get_vadjustment()
        if window.get_width() >= 440 and window.get_settings().props.gtk_xft_dpi <= 122880:
            assert adj.get_upper() <= adj.get_page_size()
        print("Editor", view.get_width(), view.get_height(), "body", adj.get_upper(),
              "visible", adj.get_page_size(), "apply", submit.get_height())
        if not apply:
            if window.get_width() == 660:
                settings = window.get_settings()
                initial = settings.props.gtk_xft_dpi
                for dpi in (196608, 73728, initial):
                    settings.props.gtk_xft_dpi = dpi
                    settle()
                    assert area.get_vadjustment().get_upper() <= area.get_height()
                    assert abs(bounds(first, view).get_height() - bounds(entries[0], view).get_height()) <= 1
            buf.set_text("Раз\nДва")
            settle(90)
            assert area.get_vadjustment().get_upper() <= area.get_height()
            assert submit.equal(bounds(button, view))
            buf.set_text("")
            assert dialog.child_focus(Gtk.DirectionType.TAB_FORWARD)
            settle(90)
            assert window.get_focus().is_ancestor(entries[0]) and not first.has_css_class("focused")
            assert dialog.child_focus(Gtk.DirectionType.TAB_BACKWARD)
            settle(90)
            assert window.get_focus() is editor and first.has_css_class("focused")
        buf.set_text(value)
        settle(90)
        assert submit.equal(bounds(button, view))
        assert area.get_vadjustment().get_upper() > area.get_height()
        if not apply:
            for field in (*entries, editor):
                assert field.grab_focus()
                settle(120)
                focus = window.get_focus()
                assert focus is field or focus.is_ancestor(field)
                assert bounds(scroll, view).contains_rect(bounds(focus, view))
            adj.set_value(adj.get_upper() - adj.get_page_size())
            settle(80)
            assert bounds(scroll, view).contains_rect(bounds(hint, view))
            dialog.close()
            settle()
            assert not c.card.held and window.shown.track.title == title
            continue
        assert button.get_mapped() and button.get_sensitive()
        button.emit("clicked")
        settle()
        assert c.card.edited and window.shown.track.title == value
        if window.get_width() == 380:
            window.feedback("Готово", saved_file=Gio.File.new_for_path(str(art)))
            settle()
            assert window.back.get_mapped() and window.compact_status.get_mapped()
            assert not window.notice.get_mapped()
            assert window.edits.get_item_attribute_value(
                window.edits.get_n_items()-1, "action", None).unpack() == "win.open-saved"
            window._hide_saved()
        window.activate_action("win.reset", None)
        assert c.card.held and not c.card.edited and c.card.track.title == title
        window.back.emit("clicked")
        settle()
        assert not c.card.held and window.shown == c.live


def children(widget):
    child = widget.get_first_child()
    while child:
        yield child
        yield from children(child)
        child = child.get_next_sibling()


def check_sizes(window, controller, art):
    settings = window.get_settings()
    cases = [
        (.75, 440, 400, 0x025194FF, "Ветер"),
        (.85, 660, 400, 0x025194FF, "Ветер"),
        (1, 660, 400, 0x025194FF, UNION),
        (1, 660, 350, 0x025194FF, UNION),
        (1, 440, 400, 0x025194FF, "Ветер"),
        (1, 449, 528, 0x025194FF, "Ветер"),
        (1.25, 572, 532, 0x025194FF, "Ветер"),
        (1.25, 622, 350, 0x025194FF, UNION),
        (1.5, 440, 420, 0x025194FF, "Ветер"),
        (1.5, 440, 400, 0x025194FF, "Ветер"),
        (1.5, 660, 400, 0x025194FF, "Ветер"),
        (1.5, 360, 350, 0x025194FF, "Утро"),
        (2, 660, 400, 0x025194FF, "Ветер"),
        (2, 440, 400, 0x025194FF, "Ветер"),
        (2, 440, 420, 0x025194FF, "Ве́тер 🥁\n風" * 12),
        (1, 360, 350, 0xFFE080FF, "Ветер"),
        (1.25, 660, 400, 0xEE5533FF, "Ветер"),
        (1.25, 440, 400, 0xEE5533FF, "Ветер"),
        (1.25, 528, 438, 0x513630FF, "Пересечение"),
        (1.25, 744, 446, 0x020202FF, POISON),
        (1, 744, 446, 0xFFFFFFFF, "За горизонтом"),
        (1.25, 440, 480, 0x000000FF, "Эхо (Live)"),
        (1.5, 800, 464, 0xBBFF00FF, "Через весь заснеженный город — Live"),
        (2, 880, 470, 0x2299EEFF, "На последнем трамвае через весь город (feat. Élan)"),
        (1.25, 360, 350, 0x808080FF, "Утро"),
        (2, 360, 350, 0x000000FF, "Последний поезд до моря"),
        (2, 380, 470, 0x121212FF, "Я" * 128),
    ]
    for scale, width, height, tint, title in cases:
        requested = width, height
        # Exercise the old constrained fallback separately from the real minimum.
        window.set_size_request(*((360, 350) if width < 440 else (440, 400)))
        window.menu.grab_focus()
        settle(50)
        settings.set_property("gtk-xft-dpi", round(96*1024*scale))
        window.set_default_size(width, height)
        cover = pixels(80, 50, tint)
        track = TrackSnapshot(title=title, artists=("Маяк", "Élan", "маяк"), album="Альбом",
                              artwork_uri=art.as_uri())
        if title == UNION:
            cover = pixels(160, 90, tint)
            track = TrackSnapshot(title=title, artists=("Audio Test Lab",), artwork_uri=art.as_uri())
        if title == POISON:
            cover = pixels(160, 90, tint)
            cover.new_subpixbuf(52, 21, 36, 30).fill(0x4D0204FF)
            track = TrackSnapshot(title=title, artists=("SAMPLE",), duration_us=192000000,
                                  artwork_uri=art.as_uri())
        cover.savev(str(art), "png", [], [])
        controller.update("one", "Плеер", PlaybackState.PLAYING, track)
        if title == POISON:
            assert not window.shown.artwork
            with patch.object(window, "get_clipboard") as clipboard:
                window.copy(track.combined_display)
                clipboard.return_value.set_content.assert_called_once()
        # At 200% wrapped captions can raise GTK's measured minimum height.
        until(lambda: window.get_width() == width and window.shown == controller.card
              and window.visible_card() == controller.card and not window.shown.artwork_pending
              and window.get_height() == max(height, window.measure(Gtk.Orientation.VERTICAL, width).minimum))
        height = window.get_height()
        settle(80)
        if (scale, width) in ((1.5, 800), (2, 360)):
            check_shortcut(window)
        assert window.shown.artwork and window.shown.track.title == title
        assert window.spread.get_width() <= window.scroll.get_width()
        assert window.actions.get_width() <= width - 2*INSET
        check_card_geometry(window)
        left, right = [bounds(b, window) for b in window.actions.buttons]
        body = window.actions.get_parent()
        top = bounds(window.scroll, body).get_y()
        margin = body.get_height() - bottom(bounds(window.image, body)) - INSET
        assert margin >= 0 and 0 <= top <= margin + 1
        assert abs(left.get_x()-(width-right.get_x()-right.get_width())) <= 1
        if title in ("Ветер", UNION):
            assert window.spread.get_height() == window.scroll.get_height()
        if title == POISON:
            assert window.text.get_child().get_visible_child_name() == "done"
            assert window.spread.get_height() == window.scroll.get_height()
            assert window.shown.tone[0] == 0
            assert window.shown.track.combined_display == "SAMPLE — " + POISON
            assert [label.get_text() for label in window.spread.labels] == ["SAMPLE", POISON, "3:12"]
            for label in window.spread.labels:
                box = bounds(label, window.scroll)
                assert 0 <= box.get_y() <= window.scroll.get_height()-box.get_height()
        for widget in (window.text, window.image, window.menu):
            area = bounds(widget, window)
            assert 0 <= area.get_x() <= width-area.get_width()
            assert 0 <= area.get_y() <= height-area.get_height()
            assert widget.get_sensitive()
        for label in window.spread.labels:
            assert label.get_selectable() and not label.get_layout().is_ellipsized()
            assert label.get_layout().get_pixel_size()[0] <= label.get_width()+1
        heading = window.spread.labels[1]
        assert heading.get_text() == " ".join(title.split())
        if width <= 380:
            assert window.spread.art_bounds is None
            layout = heading.get_layout()
            top = bounds(heading, window.scroll).get_y()
            lines = 2 if width == 380 else 1
            assert 0 < top <= window.scroll.get_height()-lines*layout.get_pixel_size()[1]/layout.get_line_count()
            adj = window.scroll.get_vadjustment()
            adj.set_value(adj.get_upper()-adj.get_page_size())
            settle(50)
            last = window.spread.labels[-1]
            assert bounds(last, window.scroll).get_y()+last.get_height() <= window.scroll.get_height()+1
            adj.set_value(0)
        for button in (window.text, window.image):
            base = bounds(button, window)
            split = bounds(button.get_last_child(), window)
            assert split.get_width() >= 30 and base.contains_rect(split)
            for part in (button, button.get_child().get_parent(), button.get_last_child()):
                assert Gtk.test_accessible_has_property(part, Gtk.AccessibleProperty.LABEL)
            for state in (("busy", "done", "normal") if button is window.image else ("done", "normal")):
                caption = button.get_child()
                caption.state(state)
                settle(45)
                assert base.equal(bounds(button, window))
                label = caption.get_visible_child().get_last_child()
                assert label.get_layout().get_pixel_size()[0] <= label.get_width()+1
                assert label.get_layout().get_pixel_size()[1] <= label.get_height()+1
                assert label.get_layout().get_line_count() <= 2
                if width == 660:
                    if scale <= 1.5:
                        assert label.get_layout().get_line_count() == 1
                    row = bounds(caption.get_visible_child(), window)
                    main = bounds(caption.get_parent(), window)
                    assert abs(row.get_center().x - main.get_center().x) <= 1
                if state == "done":
                    icon = bounds(label.get_prev_sibling(), caption)
                    assert bounds(label, caption).get_x() - icon.get_x() - icon.get_width() == ICON_GAP
                assert caption.get_transition_type() == Gtk.StackTransitionType.NONE
            assert caption.timer is None
        assert not bounds(window.text, window).intersection(bounds(window.image, window))[0]
        print(f"{scale:.0%} requested {requested}, actual {width}x{height}, actions {window.actions.get_height()}, "
              f"content {window.spread.get_height()}, visible {window.scroll.get_height()}")
        if title == POISON or width == 380 or requested == (440, 400) or (scale, width) == (1.25, 660):
            check_editor(window, title, art)
        if (scale, width) == (1.5, 800):
            check_about(window)
    return track


def check_focus(window, controller, track):
    # Hold the encoder callback until the view has changed. Never write
    # the system clipboard from this diagnostic.
    captured = window.shown
    with patch.object(window.outputs.encoder, "prepare") as prepare, \
            patch("propan_track.ui.dialogs.publish", return_value=True) as publish:
        window.output(captured, False)
        controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="Другая запись"))
        assert window.image.get_child().get_visible_child_name() == "busy"
        prepared, finish = prepare.call_args.args
        assert prepared == window.outputs.encoder.key_for(captured)
        result = Mock(abbreviated=False)
        finish(result)
        publish.assert_called_once_with(window.get_clipboard(), result)
        assert window.image.get_child().get_visible_child_name() == "normal"
        assert "предыдущего трека" in window.toast.get_title()
        window.toast.dismiss()
    controller.update("one", "Плеер", PlaybackState.PLAYING, track)
    settle(300)
    seen = set()
    for _ in range(16):
        window.child_focus(Gtk.DirectionType.TAB_FORWARD)
        seen.add(window.get_focus())
    assert {window.text.get_child().get_parent(), window.image.get_child().get_parent(),
            *window.spread.labels} <= seen
    title = window.spread.labels[1]
    title.grab_focus()
    title.select_region(0, 5)
    controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="Далее"))
    assert window.waiting and window.shown.track.title == track.title
    for keys in title.observe_controllers():
        if (isinstance(keys, Gtk.EventControllerKey)
                and keys.get_propagation_phase() == Gtk.PropagationPhase.CAPTURE
                and keys.emit("key-pressed", Gdk.KEY_Escape, 0, Gdk.ModifierType(0))):
            break
    until(lambda: not window.waiting and window.shown.track.title == "Далее")
    window.menu.grab_focus()
    check_about(window)


def check_about(window):
    size = window.get_width(), window.get_height()
    window.activate_action("win.about", None)
    settle()
    about = window.secondary_window
    assert about.get_mapped() and about.get_transient_for() is window and about.get_modal()
    assert about.get_application() is window.get_application() and about.get_destroy_with_parent()
    assert (window.get_width(), window.get_height()) == size
    window.activate_action("win.about", None)
    assert window.secondary_window is about
    close = about.get_focus()
    assert isinstance(close, Gtk.Button) and close.get_action_name() == "window.close"
    assert close.get_mapped() and close.get_sensitive()
    scroll, = (w for w in children(about) if isinstance(w, Gtk.ScrolledWindow))
    labels = {w.get_text(): w for w in children(scroll) if isinstance(w, Gtk.Label)}
    assert {APP_NAME, "Разработчик", "PropanVibe", "Версия", __version__} <= labels.keys()
    source_button, = check_signature(about)
    signature = labels["PropanVibe"].get_parent()
    version = labels[__version__]
    assert version.get_selectable()
    assert all(label.get_mapped() and not label.get_layout().is_ellipsized() for label in labels.values())
    handle, title, summary, details, actions = labels[APP_NAME].get_parent()
    assert source_button.get_parent() is actions
    assert isinstance(handle, Gtk.WindowHandle) and not handle.get_focusable()
    icon = handle.get_child()
    assert icon.get_pixel_size() == 96 and icon.get_accessible_role() == Gtk.AccessibleRole.PRESENTATION
    paintable = icon.get_paintable()
    assert paintable.get_file().get_path() == str(ROOT / "data" / f"{APP_ID}.svg")
    assert title is labels[APP_NAME]
    assert summary.get_text() == "Музыка, которой хочется поделиться"
    assert summary.get_justify() == Gtk.Justification.CENTER
    assert summary.get_layout().get_pixel_size()[0] <= summary.get_width() + 1
    group = version.get_parent()
    button = version.get_next_sibling()
    assert list(group) == [version, button] and isinstance(button, Gtk.Button)
    assert button.get_icon_name() == "edit-copy-symbolic" and button.has_css_class("flat")
    assert button.get_tooltip_text() == "Копировать версию"
    assert Gtk.test_accessible_has_property(button, Gtk.AccessibleProperty.LABEL)
    assert button.get_sensitive() and button.get_mapped() and button.get_focusable()
    assert isinstance(details.get_first_child().get_next_sibling(), Gtk.Separator)
    assert not any(isinstance(w, Gtk.Button) for w in children(details.get_first_child()))
    width, height = about.get_width(), about.get_height()
    assert DIALOG_WIDTH <= width <= 620 and height <= 500
    if window.get_settings().props.gtk_xft_dpi <= 122880:
        assert width == DIALOG_WIDTH
    logo, name, card = [inset(w, about) for w in (icon, title, details)]
    description = bounds(summary, about)
    assert abs(description.get_center().x - width/2) <= 1
    assert name.get_y() - bottom(logo) == RELATED
    assert description.get_y() - bottom(name) == COMPACT
    action_box = inset(actions, about)
    assert card.get_y() - bottom(description) == GROUP
    assert action_box.get_y() - bottom(card) == GROUP
    assert actions.get_margin_bottom() == 0 and actions.get_parent().get_margin_bottom() == INSET
    assert logo.get_y() - bounds(scroll, about).get_y() == RELATED
    for key, value in (("Разработчик", signature), ("Версия", group)):
        left, right = bounds(labels[key], details), bounds(value, details)
        assert left.get_y() == right.get_y()
        assert left.get_x() == details.get_width() - right.get_x() - right.get_width() == GROUP
        assert right.get_x() - left.get_x() - left.get_width() >= RELATED
    assert bounds(labels["Разработчик"], details).get_y() == COMPACT
    assert details.get_height() - bottom(bounds(version, details)) == COMPACT
    number, target = bounds(version, details), bounds(button, details)
    assert target.get_x() - number.get_x() - number.get_width() == COMPACT
    assert abs(number.get_center().y - target.get_center().y) <= 1
    assert target.get_width() >= 32 and target.get_height() >= 32
    assert details.get_height() == 4*COMPACT + 1 + sum(r.get_height() for r in details if isinstance(r, Adw.WrapBox))
    def positions():
        widgets = (close, scroll, handle, icon, details, signature, *signature, group, button,
                   *labels.values(), *details)
        return [(r.get_x(), r.get_y(), r.get_width(), r.get_height())
                for r in (bounds(widget, about) for widget in widgets)]

    def check_frame(symbol):
        until(lambda: button.get_icon_name() == symbol)
        frames = []

        def tick(widget, clock):
            frames.append(clock.get_frame_counter())
            return len(frames) < 2

        about.add_tick_callback(tick)
        until(lambda: len(frames) == 2)
        assert button.get_icon_name() == symbol
        assert positions() == original and (about.get_width(), about.get_height()) == (width, height)

    original = positions()
    with patch.object(window, "copy_plain_text", return_value=True) as copy:
        button.emit("clicked")
        copy.assert_called_once_with(__version__)
    check_frame("object-select-symbolic")
    check_frame("edit-copy-symbolic")
    adj = scroll.get_vadjustment()
    if height < 500:
        assert adj.get_upper() <= adj.get_page_size()
        assert height - bottom(action_box) == INSET
    print("About", window.get_settings().props.gtk_xft_dpi, size, (width, height))
    if window.get_settings().props.gtk_xft_dpi == 196608:
        about.set_default_size(960, 620)
        until(lambda: about.get_width() == 960)
        wide = bounds(details, about)
        assert wide.get_width() == card.get_width() and abs(wide.get_center().x - 480) <= 1
        about.set_default_size(360, 340)
        until(lambda: about.get_width() == 360)
        inset(details, about)
        check_signature(about)
        # A short release number fits beside the label. Keep exercising the
        # wrapped layout with a long synthetic version as well.
        row = group.get_parent()
        key = labels["Версия"]
        for text in (__version__, "2.3.4-stage5.67"):
            version.set_text(text)
            settle()
            left, right = bounds(key, details), bounds(group, details)
            natural = sum(w.measure(Gtk.Orientation.HORIZONTAL, -1).natural for w in (key, group))
            print("About version", text, natural, row.get_width(), left.get_y(), right.get_y())
            if natural + RELATED <= row.get_width():
                assert left.get_y() == right.get_y()
                assert right.get_x() - left.get_x() - left.get_width() >= RELATED
            else:
                assert right.get_y() - bottom(left) == COMPACT
            assert right.get_x() + right.get_width() == details.get_width() - GROUP
            assert abs(bounds(button, group).get_center().y - bounds(version, group).get_center().y) <= 1
            assert version.get_layout().get_line_count() == 1
            assert not version.get_layout().is_ellipsized()
        version.set_text(__version__)
        settle()
    about.set_focus_visible(True)
    assert about.child_focus(Gtk.DirectionType.TAB_FORWARD) and about.get_focus() is version
    until(lambda: bounds(scroll, about).contains_rect(bounds(version, about)))
    assert about.child_focus(Gtk.DirectionType.TAB_FORWARD) and about.get_focus() is button
    until(lambda: bounds(scroll, about).contains_rect(bounds(button, about)))
    assert button.has_focus()  # Visible focus is checked with real Tab in gui_about.
    assert about.child_focus(Gtk.DirectionType.TAB_FORWARD) and about.get_focus() is source_button
    until(lambda: bounds(scroll, about).contains_rect(bounds(source_button, about)))
    assert about.child_focus(Gtk.DirectionType.TAB_BACKWARD) and about.get_focus() is button
    assert about.child_focus(Gtk.DirectionType.TAB_BACKWARD) and about.get_focus() is version
    assert about.child_focus(Gtk.DirectionType.TAB_BACKWARD) and about.get_focus() is close
    assert (window.get_width(), window.get_height()) == size
    window.controller.update("one", "Chrome", PlaybackState.PLAYING, TrackSnapshot(title="Обновление"))
    assert window.shown.track.title == "Обновление"
    about.close()
    settle()
    assert window.secondary_window is None and not about.get_mapped()
    assert window.get_focus().is_ancestor(window.menu)


def check_shortcut(window):
    """Layout/lifecycle and failure checks. Actual input is qualified separately."""
    from propan_track.services import shortcut as s
    from propan_track.ui.shortcut import CaptureSession, DENIED, ShortcutPage

    assert os.environ["GSETTINGS_BACKEND"] == "memory"
    parent_size = window.get_width(), window.get_height()
    with patch.dict(os.environ, XDG_CURRENT_DESKTOP="GNOME"), \
            patch.object(s, "_launcher", return_value=ROOT / "scripts/run.sh"), \
            patch.object(CaptureSession, "begin"):
        def open_page():
            window.activate_action("win.shortcut", None)
            settle()
            dialog = window.secondary_window
            page = next(w for w in children(dialog) if isinstance(w, ShortcutPage))
            assert dialog.get_modal() and dialog.get_focus() is page.field
            assert page.field.get_focusable() and not isinstance(page.field, Gtk.Button)
            assert Gtk.test_accessible_has_property(page.field, Gtk.AccessibleProperty.DESCRIPTION)
            window.activate_action("win.shortcut", None)
            assert window.secondary_window is dialog
            return dialog, page

        dialog, page = open_page()
        adapter = page.adapter
        assert not page.candidate and not page.apply.get_sensitive()
        ordinary = dialog.get_width(), dialog.get_height()
        footer = inset(page.actions, dialog)
        field = inset(page.field, dialog)
        assert footer.get_y() - bottom(field) == FOOTER_GAP
        assert not any(isinstance(w, Gtk.Button) for w in children(page.field))

        def empty_field():
            assert page.empty.get_mapped() and not page.caps.get_mapped()
            empty = bounds(page.empty, page.field)
            assert abs(2*empty.get_x() + empty.get_width() - page.field.get_width()) <= 1
            assert abs(2*empty.get_y() + empty.get_height() - page.field.get_height()) <= 1

        def centered_caps():
            assert page.caps.get_mapped() and not page.empty.get_mapped()
            caps = bounds(page.caps, page.field)
            assert abs(2*caps.get_x() + caps.get_width() - page.field.get_width()) <= 1
            assert abs(2*caps.get_y() + caps.get_height() - page.field.get_height()) <= 1

        def key_names():
            return [w.get_text() for w in children(page.caps) if w.has_css_class("shortcut-key")]

        def geometry():
            settle(80)
            assert (window.get_width(), window.get_height()) == parent_size
            left, right = [bounds(button, dialog) for button in (page.cancel, page.apply)]
            assert abs(left.get_width() - right.get_width()) <= 1
            assert left.get_height() == right.get_height() >= ACTION_HEIGHT
            for area in (left, right):
                assert area.get_y() >= 0 and bottom(area) <= dialog.get_height()
            assert dialog.get_height() - bottom(right) == INSET
            if left.get_y() == right.get_y():
                assert right.get_x() - left.get_x() - left.get_width() == ACTION_GAP
            else:
                assert right.get_y() - bottom(left) == ACTION_GAP
            hint = bounds(page.feedback, page)
            assert hint.get_y() == 0
            assert bounds(page.field, page).get_y() - bottom(hint) == RELATED
            if dialog.get_width() >= 440:
                assert page.cancel.get_allocation().y == page.apply.get_allocation().y
            if (dialog.get_width(), dialog.get_height()) == ordinary:
                assert bounds(page.actions, dialog).equal(footer)
                assert bounds(page.field, dialog).equal(field)

        def draft(value):
            page.edit.replace(value)
            page._display()
            page._set(page._check())
            geometry()

        empty_field()
        geometry()
        # Synthetic callbacks exercise release/repeat guards, not native delivery.
        controller = Mock()
        controller.get_current_event.return_value.get_level.return_value = 0
        controller.get_current_event.return_value.get_layout.return_value = 0
        page.session.granted = True
        page.waiting = False
        ctrl, alt = s.MOD.CONTROL_MASK, s.MOD.ALT_MASK
        for key, code, state in ((Gdk.KEY_Control_L, 37, 0), (Gdk.KEY_Alt_L, 64, ctrl),
                                 (Gdk.KEY_m, 58, ctrl | alt)):
            assert page.key_pressed(controller, key, code, s.MOD(state))
        assert page.candidate == "<Control><Alt>m" and not page.ready
        assert page.key_pressed(controller, Gdk.KEY_m, 58, ctrl | alt)
        for key, code in ((Gdk.KEY_m, 58), (Gdk.KEY_Alt_L, 64), (Gdk.KEY_Control_L, 37)):
            page._released(controller, key, code, 0)
        assert page.ready
        page.key_pressed(controller, Gdk.KEY_Control_L, 37, s.MOD(0))
        page.key_pressed(controller, Gdk.KEY_m, 58, ctrl)
        page._released(controller, Gdk.KEY_Control_L, 37, 0)
        page.cancel.grab_focus()
        assert not page.ready  # The main key is still down after its modifiers.
        page.apply.emit("clicked")
        assert not adapter.read().binding
        page._released(controller, Gdk.KEY_m, 58, 0)
        page.field.grab_focus()
        draft("<Control><Alt>m")
        page.session.granted = True
        page.key_pressed(controller, Gdk.KEY_Control_L, 37, s.MOD(0))
        assert key_names() == ["Ctrl"]
        centered_caps()
        page._released(controller, Gdk.KEY_Control_L, 37, 0)
        assert key_names() == ["Ctrl", "Alt", "M"] and page.ready
        centered_caps()
        draft("<Super><Control><Alt><Shift>w")
        assert key_names() == ["Super", "Ctrl", "Alt", "Shift", "W"]
        centered_caps()
        assert len({bounds(w, page.caps).get_y() for w in children(page.caps)
                    if w.has_css_class("shortcut-key")}) == 1
        draft("<Control><Alt>m")
        assert not page.key_pressed(controller, Gdk.KEY_Tab, 23, s.MOD(0))
        assert page.key_pressed(controller, Gdk.KEY_Return, 36, s.MOD(0))
        assert page.ready and not adapter.read().binding
        assert page.cancel.grab_focus()
        assert dialog.child_focus(Gtk.DirectionType.TAB_BACKWARD)
        assert dialog.get_focus() is page.field
        assert page.cancel.grab_focus()
        settle(30)
        assert not page.session.active and not page.session.granted
        assert page.candidate == "<Control><Alt>m"
        assert not page.key_pressed(controller, Gdk.KEY_space, 65, s.MOD(0))
        page.field.grab_focus()
        draft("<Control><Alt>m")
        assert page.ready
        page.down[37] = Gdk.KEY_Control_L
        page._sensitivity()
        assert not page.ready and not page.apply.get_sensitive()
        page._released(None, Gdk.KEY_Control_L, 37, 0)
        assert page.ready
        with patch.object(adapter, "change", side_effect=s.ShortcutError(s.FAILED)):
            page.apply.emit("clicked")
        assert page.candidate == "<Control><Alt>m" and page.verdict.reason == s.FAILED
        assert dialog.get_mapped() and not adapter.read().binding
        geometry()
        draft("<Super>a")
        assert not page.ready and "уже используется" in page.reason.get_text()
        draft("<Control><Alt>m")
        other = adapter._item("/other/")
        other.set_string("name", "Тестовое приложение")
        adapter.media.set_strv(s.LIST, ["/other/"])
        settle(80)
        other.set_string("binding", page.candidate)
        until(lambda: "Тестовое приложение" in page.reason.get_text())
        assert page.candidate == "<Control><Alt>m" and "Тестовое приложение" in page.reason.get_text()
        geometry()
        other.reset("binding")
        until(lambda: page.ready)
        with patch.object(adapter, "scan", side_effect=OSError):
            page._set(page._check(force=True))
            assert not page.ready and page.candidate
        draft("<Control><Alt>m")
        page.apply.emit("clicked")
        settle()
        assert not dialog.get_mapped() and adapter.read().binding == "<Control><Alt>m"
        assert page.closed and not page.connections and not page.handlers and not page.session.active
        dialog, page = open_page()
        assert page.candidate == adapter.read().binding and not page.ready
        assert page.disable.get_visible() and page.disable.get_sensitive()
        assert key_names() == ["Ctrl", "Alt", "M"]
        centered_caps()
        assigned = bounds(page.field, dialog)
        assert bounds(page.disable, dialog).get_y() - bottom(assigned) == COMPACT
        assert bounds(page.actions, dialog).get_y() - bottom(bounds(page.disable, dialog)) == COMPACT
        page.disable.emit("clicked")
        assert page.candidate == "" and page.ready and adapter.read().binding
        assert not page.disable.get_sensitive() and dialog.get_focus() is page.field
        settle(80)
        empty_field()
        assert assigned.equal(bounds(page.field, dialog))
        page.cancel.emit("clicked")
        settle()
        assert adapter.read().binding
        dialog, page = open_page()
        draft("<Control><Alt>m")
        assert not page.ready and page.disable.get_sensitive()
        page.session.granted = True
        page.waiting = False
        assert page.key_pressed(controller, Gdk.KEY_BackSpace, 22, s.MOD(0))
        assert page.candidate == "" and page.ready and not page.disable.get_sensitive()
        draft("<Control><Alt>j")
        assert page.disable.get_sensitive()
        adapter.item.set_string("binding", "<Control><Alt>k")
        until(lambda: page.stale)
        assert not page.ready and page.candidate == "<Control><Alt>j"
        dialog.close()
        settle()
        with patch.object(s, "_launcher", side_effect=s.ShortcutError(s.UNAVAILABLE)):
            dialog, page = open_page()
            assert page.candidate == "<Control><Alt>k" and page.settings.get_visible()
            page.disable.emit("clicked")
            assert page.ready
            page.apply.emit("clicked")
        settle()
        assert not adapter.read().binding and adapter.media.get_strv(s.LIST) == ["/other/"]
        adapter.media.reset(s.LIST)
        other.reset("name")
        dialog, page = open_page()
        draft("<Control><Alt>m")
        page.down[37] = Gdk.KEY_Control_L
        page._inhibited(False, True)
        page._released(None, Gdk.KEY_Control_L, 37, 0)
        assert page.reason.get_text() == DENIED and not page.ready
        assert page.settings.get_visible()
        centered_caps()  # Revocation preserves the displayed draft but blocks applying it.
        geometry()
        assert bottom(bounds(page.settings, dialog)) < field.get_y()
        dialog.set_default_size(360, 340)
        settle()
        geometry()
        for target in (page.field, page.cancel, page.apply):
            if target.get_sensitive():
                assert target.grab_focus()
        dialog.close()
        settle()
        assert not page.connections and not page.handlers and not page.check_id and not page.arm_id
        refs = weakref.ref(dialog), weakref.ref(page)
        del page, dialog, target
        gc.collect()
        assert all(ref() is None for ref in refs), "closed capture window retained"
        assert window.secondary_window is None and window.get_focus().is_ancestor(window.menu)
        print("Shortcut GTK layout and logic", window.get_settings().props.gtk_xft_dpi)


def check_resize(window, controller):
    controller.update("one", "Chrome", PlaybackState.PLAYING, TrackSnapshot(
        title=UNION, artists=("Audio Test Lab",)))
    settle()
    title = window.spread.labels[1]
    title.grab_focus()
    title.select_region(0, 6)
    row = window.actions.row_width() + 2 * INSET
    center = max(row, window.get_size_request()[0] + 4)
    single = window.actions.measure(Gtk.Orientation.HORIZONTAL, -1).natural + 2*INSET
    stacked = window.actions.stacked
    previous = {}
    sizes = sorted({center+i for i in range(-4, 5)} | {single-1, single, single+1, 527, 528, 529, 565, 566})
    for width in (*sizes, *reversed(sizes[:-1])):
        height = 410 + 2*min(4, width - center)
        window.set_default_size(width, height)
        until(lambda: window.get_width() == width and window.get_height() == height)
        settle(60)
        left, right = [bounds(b, window) for b in window.actions.buttons]
        assert left.get_height() == right.get_height() and not left.intersection(right)[0]
        stacked = width < row + (INSET if stacked and row > 440 else 0)
        assert (left.get_y() != right.get_y()) == stacked
        if width >= single:
            assert window.brand.get_mapped()
        assert not window.spread.portrait
        check_card_geometry(window)
        assert bottom(right) <= height - INSET
        assert window.actions.get_width() == width - 2*INSET
        assert title.get_selection_bounds() == (True, 0, 6) and window.get_focus() is title
        caption = window.image.get_child().get_visible_child().get_last_child()
        count = caption.get_layout().get_line_count()
        assert count == 1
        assert left.get_height() == ACTION_HEIGHT
        mode = (window.spread.slot, left.get_y(), right.get_y(), count, left.get_width(), right.get_width())
        prior = previous.setdefault(width, mode)
        assert prior[0] == mode[0]
        if not row <= width < row + INSET:
            assert prior == mode
        print("resize", width, mode)
    assert 0 <= previous[center][0] - previous[center-1][0] <= 1
    if center > row:
        assert previous[center-4][0] and previous[center-4][1] == previous[center-4][2]
    window._clear_selection()
    window.menu.grab_focus()


def check_small_drags(window, controller, art):
    """Reverse by one pixel at each of the old breakpoints, with 125% text."""
    pixels(180, 100).savev(str(art), "png", [], [])
    controller.update("one", "Chrome", PlaybackState.PAUSED, TrackSnapshot(
        title="Пересечение", artists=("SAMPLE - Topic",), duration_us=183000000,
        artwork_uri=art.as_uri()))
    until(lambda: window.shown.artwork is not None)
    title = window.spread.labels[1]
    title.grab_focus()
    title.select_region(2, 9)
    row = window.actions.row_width() + 2*INSET

    def resize(width, height, portrait):
        window.set_default_size(width, height)
        until(lambda: (window.get_width(), window.get_height()) == (width, height))
        settle(50)
        check_card_geometry(window)
        assert window.brand.get_mapped() and not window.static_status.get_layout().is_ellipsized()
        assert window.spread.portrait == portrait and window.spread.art_bounds
        assert title.get_selection_bounds() == (True, 2, 9) and window.get_focus() is title
        assert window.spread.get_height() == window.scroll.get_height()
        for label in window.spread.labels:
            assert label.get_mapped() and label.get_layout().get_line_count() == 1
        # A row disappearing moves both the title and first action down
        # by half its height. Compare positions in the remaining space.
        point = bounds(title, window).origin
        point.y += window.actions.get_height()/2
        return point

    previous = None
    for width in (row+INSET, row, row-1, row, row-1, 498, 497, 498, 475, 474, 475,
                  440, 474, 497, row, row+1, row-1, row+INSET-1, row+INSET):
        point = resize(width, 400, False)
        if previous:
            assert abs(point.y - previous.y) <= 1
            assert abs(point.x - previous.x) <= abs(width - last_width) + 1
        previous, last_width = point, width
    for height in (400, 456, 467, 456, 488, 510, 495, 550):
        resize(440, height, False)
    for height in (578, 511, 457, 454, 458, 489, 578):
        resize(440, height, True)
    previous = resize(row-1, 578, True)
    for width in (row, row-1, row, row+1, row):
        point = resize(width, 578, True)
        assert abs(point.y - previous.y) <= 1 and abs(point.x - previous.x) <= 1
        previous = point
    # Drag a corner out and back, crossing both edges of the button wrap
    # range. Only the actual change in row count should shift the group.
    widths = sorted({440, 460, 480, 560, 600, 660, 720, 800, 900} |
                    {edge+i for edge in (row, row+INSET) for i in (-1, 0, 1)})
    previous = None
    for width in (*widths, *reversed(widths[:-1])):
        height = 400 + round((width-440)*.65)
        point = resize(width, height, False)
        first = bounds(window.text, window).get_y()
        assert first - bottom(bounds(window.scroll, window)) == FOOTER_GAP - PAGE_PADDING
        first += window.actions.get_height()/2
        if previous:
            delta = max(abs(width-last_width), abs(height-last_height))
            assert abs(first-last_first) <= delta + 1
            assert abs(point.y-previous.y) <= delta + 1
        previous, last_first, last_width, last_height = point, first, width, height
    window._clear_selection()
    window.menu.grab_focus()
    # A suffix close to a wrap point should stay on its line through
    # the same drag. Inspect actual Pango breaks, not just the label box.
    controller.update("one", "Chrome", PlaybackState.PAUSED, TrackSnapshot(
        title="Пересечение (Live)", artists=("SAMPLE - Topic",), artwork_uri=art.as_uri()))
    settle()
    breaks = None
    for width in (440, 475, 498, 501, 497, 474, 440):
        window.set_default_size(width, 400)
        until(lambda: (window.get_width(), window.get_height()) == (width, 400))
        settle(50)
        check_card_geometry(window)
        lines = [line.start_index for line in title.get_layout().get_lines_readonly()]
        if breaks is None:
            breaks = lines
        assert len(lines) == 2 and lines == breaks
    print("Stable header, artwork and track lines during small drags OK")


def check_centering(window, controller, art):
    """Bisect resize paths and compare the visible edges in both directions."""
    def path(start, end):
        if max(abs(a-b) for a, b in zip(start, end)) <= 40:
            return [start]
        middle = tuple((a+b)//2 for a, b in zip(start, end))
        return path(start, middle) + path(middle, end)

    pixels(180, 100).savev(str(art), "png", [], [])
    controller.update("one", "Chrome", PlaybackState.PAUSED, TrackSnapshot(
        title="Облака", artists=("SAMPLE - Topic",), duration_us=251000000, artwork_uri=art.as_uri()))
    until(lambda: window.shown.artwork is not None)
    spread = window.spread
    body = window.actions.get_parent()
    minimum = window.get_size_request()
    errors = []
    for end in ((1500, 400), (440, 900), (1500, 900)):
        sizes = path(minimum, end)
        for width, height in (*sizes, end, *reversed(sizes)):
            window.set_default_size(width, height)
            until(lambda: (window.get_width(), window.get_height()) == (width, height))
            settle(40)
            check_card_geometry(window)
            assert spread.get_height() == window.scroll.get_height() and spread.art_bounds
            frame = render.cover_frame(window.shown.artwork, *spread.art_bounds, portrait=spread.portrait).bounds
            block = bounds(spread.block, window)
            y = bounds(spread, window).get_y()
            above = min(y + frame.get_y(), block.get_y())
            below = window.get_height() - bottom(bounds(window.image, window))
            gap = bounds(window.text, window).get_y() - max(y + bottom(frame), bottom(block))
            header = window.get_height() - body.get_height()
            top_inset = header - card.header_shift(window.get_height(), header)
            above -= top_inset
            if height >= 800:
                assert top_inset == 0, (width, height, header, top_inset)
            elif height <= 400:
                assert top_inset == header - round(header * 0.25), (width, height, header, top_inset)
            if y > header:
                errors.append(abs(above - below))
                assert errors[-1] <= 2, (width, height, above, below)
            else:
                assert y == header and above >= below - 2, (width, height, above, below)
            assert 29 <= gap <= 31, (width, height, gap)
    print("Centered composition", len(errors), "sizes, maximum margin difference", max(errors))


def check_track_spacing(window, controller, art):
    """A short year moving between lines used to shift the whole track by 32 px."""
    pixels(180, 100).savev(str(art), "png", [], [])
    text = 'Weronie x Larigse Type Beat "CONVIO" Instru Rap Sombre 2026 (Prod. Sumerpacy!)'
    controller.update("one", "Chrome", PlaybackState.PLAYING, TrackSnapshot(
        title=text, artists=("Sumerpacy!",), duration_us=179000000, artwork_uri=art.as_uri()))
    until(lambda: window.shown.artwork is not None)
    window.get_settings().props.gtk_xft_dpi = 122880
    settle()
    spread = window.spread
    title = spread.labels[1]
    title.grab_focus()
    title.select_region(2, 8)

    def resize(width):
        window.set_default_size(width, 400)
        until(lambda: (window.get_width(), window.get_height()) == (width, 400))
        settle(60)
        check_card_geometry(window)
        assert spread.get_height() == window.scroll.get_height()
        assert title.get_selection_bounds() == (True, 2, 8) and title.get_text() == text
        return [line.start_index for line in title.get_layout().get_lines_readonly()]

    previous = None
    for width in (708, 717, 719, 720, 719, 722, 718, 726, 762, 719, 720, 704, 708):
        breaks = resize(width)
        assert len(breaks) == 3
        frame = render.cover_frame(window.shown.artwork, *spread.art_bounds).bounds
        x = bounds(window.scroll, window).get_x() + frame.get_x()
        label = bounds(title, window)
        if width == 708:
            assert 84 <= x <= 86
            assert 25 <= label.get_x() - x - frame.get_width() <= 27
        if previous:
            last_width, last_x, last_label, last_breaks = previous
            delta = abs(width - last_width)
            assert breaks == last_breaks
            assert abs(last_x - x) <= delta + 1
            assert abs(last_label.get_x() - label.get_x()) <= delta + 1
            assert last_label.get_y() == label.get_y()
        previous = width, x, label, breaks
    # Find the next real word break and immediately reverse across it.
    # Changing a constant to move the old boundary would fail this test.
    for width in range(764, 841, 4):
        current = resize(width)
        if current != breaks:
            for near in (width-4, width, width-1, width+1, width-3):
                assert resize(near) == current
            break
    else:
        raise AssertionError("No wrap transition in the wider sample")
    if args.scale is None:
        heights = []
        for width in range(900, 1101, 10):
            assert len(resize(width)) == 2
            heights.append(title.get_height())
        assert len(set(heights)) > 3
        assert max(abs(a-b) for a, b in zip(heights, heights[1:])) <= 5
    window._clear_selection()
    window.menu.grab_focus()
    print("Balanced track margins and stable multiline title OK")


def check_resize_frames(window, controller, art):
    """Catch even a single paint with a trailing year on a third line."""
    pixels(180, 100).savev(str(art), "png", [], [])
    text = 'Lugai x NEV1 Type Beat - "MÎBEA" | Instru Kard Belia 2026'
    controller.update("one", "Chrome", PlaybackState.PLAYING, TrackSnapshot(
        title=text, artists=("MBTones",), duration_us=128000000, artwork_uri=art.as_uri()))
    window.set_default_size(940, 400)
    until(lambda: window.get_width() == 940 and window.shown.artwork is not None)
    settle()
    spread = window.spread
    artist, title, details = spread.labels
    title.grab_focus()
    title.select_region(2, 8)
    frames = []

    def record(clock):
        cover = render.cover_frame(window.shown.artwork, *spread.art_bounds).bounds
        breaks = tuple(line.start_index for line in title.get_layout().get_lines_readonly())
        frames.append((window.get_width(), breaks, cover.get_x(), bounds(title, spread).get_x(),
                       bounds(artist, spread).get_y(), bounds(details, spread).get_y()))

    clock = window.get_frame_clock()
    handler = clock.connect("after-paint", record)
    try:
        for width in (922, 910, 903, 868, 845, 842, 841, 840, 839, 838, 835, 831, 827, 841, 835, 861,
                      844, 840, 821, 800, 770, 752, 728, 747, 748, 749, 781, 826, 859, 909, 936):
            window.set_default_size(width, 400)
            until(lambda: frames and frames[-1][0] == width)
            check_card_geometry(window)
            assert title.get_selection_bounds() == (True, 2, 8) and window.get_focus() is title
            assert title.get_text() == text and not title.get_layout().is_ellipsized()
        settle()
        check_card_geometry(window)
    finally:
        clock.disconnect(handler)
    assert all(len(frame[1]) == 2 for frame in frames), [f for f in frames if len(f[1]) != 2]
    for before, after in zip(frames, frames[1:]):
        assert before[1] == after[1], (before, after)
        delta = after[0] - before[0]
        if delta == 0:
            assert before == after, (before, after)
        # Neither the cover nor the title should move against the drag.
        for a, b in zip(before[2:4], after[2:4]):
            assert (b-a) * delta >= 0, (before, after)
        assert all(abs(a-b) <= abs(delta) + 1 for a, b in zip(before[2:], after[2:])), (before, after)
    window._clear_selection()
    window.menu.grab_focus()
    print("Stable cover, title and details on every resize frame OK")


def check_static_wrap(window, controller, art):
    """Keep selection and hit targets on the final layout from the first paint."""
    settings = window.get_settings()
    settings.props.gtk_xft_dpi = 122880
    pixels(160, 90).savev(str(art), "png", [], [])
    controller.update("one", "Chrome", PlaybackState.PLAYING, TrackSnapshot(
        title="WT Casual toon 30 LT BONUS EN", artists=("Радио",), duration_us=30000000,
        artwork_uri=art.as_uri()))
    until(lambda: window.shown.artwork is not None)
    spread = window.spread
    title = spread.labels[1]

    # A 1920 × 1080 output at 200% has only 960 × 540 logical pixels.
    start, height = (930, 470) if args.scale else (1000, 710)

    def resize(width):
        window.set_default_size(width, height)
        until(lambda: window.get_width() == width and window.get_height() == height)

    resize(start)
    settle()
    for wide in range(start, 740, -5):
        resize(wide)
        if title.get_layout().get_line_count() == 2:
            break
    narrow, wide = wide, wide + 25
    wrapped = spread.side_x
    resize(wide)
    assert title.get_layout().get_line_count() == 1 and wrapped - spread.side_x > 60
    single = spread.side_x
    frames = []

    def record(clock):
        frame = render.cover_frame(window.shown.artwork, *spread.art_bounds).bounds
        text = bounds(spread.block, spread)
        assert text.get_x() - frame.get_x() - frame.get_width() >= INSET - 1
        assert text.get_x() + text.get_width() <= spread.get_width() + 1
        assert title.get_selection_bounds() == (True, 2, 8)
        assert spread.over_cover(frame.get_center().x, frame.get_center().y)
        frames.append((window.get_width(), spread.side_x))

    settings.props.gtk_enable_animations = True
    title.grab_focus()
    title.select_region(2, 8)
    resize(wide + 1)
    resize(wide)
    settle()
    clock = window.get_frame_clock()
    handler = clock.connect("after-paint", record)
    try:
        for width, end in ((narrow, wrapped), (wide, single)):
            frames.clear()
            resize(width)
            settle()
            assert {x for size, x in frames if size == width} == {end}, frames
            check_card_geometry(window)
        resize(narrow)
        settle(45)
        resize(wide)
        settle(250)
        assert spread.side_x == single and title.get_layout().get_line_count() == 1
    finally:
        clock.disconnect(handler)
        settings.props.gtk_enable_animations = False
        window._clear_selection()
        window.menu.grab_focus()
    print("Immediate wrap, reversal and live selection OK")


def check_reflow(window, controller):
    player = "Музыка в браузере с очень длинным названием окна " * 2
    controller.update("one", player, PlaybackState.PLAYING, TrackSnapshot(
        title="Рассвет над заснеженным городом — концертная запись",
        artists=("Зимнее солнце",), album="И снова с тобой", duration_us=205000000))
    settle()
    title = window.spread.labels[1]
    title.grab_focus()
    title.select_region(0, 7)

    def resize(width, height, scale=1):
        window.get_settings().props.gtk_xft_dpi = round(96*1024*scale)
        window.set_default_size(width, height)
        try:
            until(lambda: (window.get_width(), window.get_height()) == (width, height))
        except AssertionError:
            print('Reflow allocation', (width, height, scale), 'actual', window.get_width(), window.get_height(),
                  'minimum', window.measure(Gtk.Orientation.HORIZONTAL, -1).minimum,
                  window.measure(Gtk.Orientation.VERTICAL, width).minimum, flush=True)
            raise
        settle(100)
        check_card_geometry(window)
        assert title.get_selection_bounds() == (True, 0, 7) and window.get_focus() is title
        assert not title.get_layout().is_ellipsized()
        return bounds(window.image, window).get_y()

    # No sideways jump when a nearly square window grows by a pixel.
    for height in (439, 440, 441, 440):
        resize(440, height)
        assert window.spread.slot
    # A tall single column can show artwork before the old 600 px threshold.
    resize(440, 585)
    assert window.spread.portrait and window.spread.art_bounds
    # One half of a 1920x1080 display at UI scale 125%. Keep the same
    # orientation as text grows and the buttons run out of horizontal room.
    for scale in (.75, 1, 1.25, 1.5, 1.75, 2, 1):
        resize(768, 864, scale)
        assert window.spread.portrait and window.spread.art_bounds
    # Inside each orientation the footer follows the available height.
    heights = (660, 720, 737, 738, 740, 760, 780, 870, 880)
    previous = {}
    for height in (*heights, *reversed(heights[:-1])):
        y = resize(660, height)
        assert previous.setdefault((height, window.spread.portrait), y) == y
        if height == heights[0]:
            assert window.spread.slot
        if height == heights[-1]:
            assert window.spread.portrait and window.spread.art_bounds
    for a, b in zip(heights, heights[1:]):
        for portrait in (False, True):
            if (a, portrait) in previous and (b, portrait) in previous:
                assert 0 <= previous[b, portrait] - previous[a, portrait] <= b - a + 1
    # Small reversals during a drag must not alternate between both layouts.
    side = window.spread.slot
    for height in (738, 735, 724, 736, 700, 661):
        resize(660, height)
        assert window.spread.portrait
        assert window.spread.art_bounds[3] <= side
    for height in (660, 720, 730, 737):
        resize(660, height)
        assert not window.spread.portrait
    # At fixed width, small text must not shrink the group. Large text
    # uses the space beside a height-limited cover without extra scrolling.
    resize(900, 400)
    width = window.scroll.get_width()
    for scale in (.75, 2, .85, 1):
        resize(900, 400, scale)
        assert window.scroll.get_width() == width
        assert window.spread.get_height() == window.scroll.get_height()
        assert window.brand.get_mapped() and window.static_source.get_layout().is_ellipsized()
    window._clear_selection()
    window.menu.grab_focus()
    controller.update("other", "Плеер", PlaybackState.PAUSED, TrackSnapshot(title="Пауза"))
    settle()
    assert window.sources.get_mapped() and window.source.get_layout().is_ellipsized()
    check_card_geometry(window)
    controller.remove("other")
    controller.update("one", player, PlaybackState.PLAYING, TrackSnapshot(
        title="Дорога к морю — концертная версия", artists=("Белый шум",),
        album="За горизонтом", duration_us=205000000))
    settle()
    title.grab_focus()
    title.select_region(0, 7)
    for width in (440, 660):
        resize(width, 400, 2)
        assert window.spread.get_height() == window.scroll.get_height()
    for width in (959, 960, 959):
        resize(width, 600)
        assert title.get_layout().get_line_count() == 1
    window._clear_selection()
    window.menu.grab_focus()
    print("Reflow, long sources and live text scaling OK")


def check_text_targets(window, controller, art):
    def resize(width, height):
        window.set_default_size(width, height)
        until(lambda: (window.get_width(), window.get_height()) == (width, height))
        settle()
        check_card_geometry(window)

    def show(name, uri=None):
        controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(
            title=name, artists=("Маяк",), duration_us=183000000, artwork_uri=uri))
        until(lambda: not window.shown.artwork_pending)
        settle()

    def pick(label, x, row=.5):
        box = bounds(label, window)
        return window.pick(box.get_x() + x, box.get_y() + row * box.get_height(),
                           Gtk.PickFlags.INSENSITIVE)

    spread = window.spread
    artist, title, details = spread.labels
    show("Шум осеннего дождя Май")
    resize(660, 400)
    assert title.get_layout().get_line_count() == 2
    # The same x is on the first line but past the end of the second.
    assert pick(title, 202, .25) is title
    assert pick(title, 202, .75) in window.background
    for label in spread.labels:
        assert pick(label, 8, .25) is label
        assert pick(label, label.get_width()-8, .75) in window.background
    show("Пересечение")
    resize(440, 400)
    title.grab_focus()
    title.select_region(2, 8)
    for height, portrait in ((782, True), (400, False), (782, True)):
        resize(440, height)
        assert spread.portrait == portrait and spread.art_bounds
        assert title.get_selection_bounds() == (True, 2, 8) and window.get_focus() is title
    for label in spread.labels:
        assert pick(label, label.get_width()/2) is label
        assert pick(label, 8) in window.background
        assert pick(label, label.get_width()-8) in window.background
    window._clear_selection()
    window.menu.grab_focus()
    footer = bounds(window.actions, window)
    pixels(160, 90).savev(str(art), "png", [], [])
    show("Шум осеннего дождя Май", art.as_uri())
    check_card_geometry(window)
    assert window.shown.artwork and spread.art_bounds
    assert pick(title, title.get_width()/2, .75) is title
    assert pick(title, title.get_width()/2 + 90, .75) in window.background
    assert footer.get_width() == window.actions.get_width()
    show("Длинное название " * 60, art.as_uri())
    assert not spread.art_bounds and spread.get_height() > window.scroll.get_height()
    assert bottom(bounds(window.image, window)) == window.get_height() - INSET
    print("Text targets and portrait layout OK")


def check_long_card(window, controller):
    window.set_default_size(980, 740)
    until(lambda: (window.get_width(), window.get_height()) == (980, 740))
    album = "Альбом с очень длинным названием для проверки геометрии"
    _, title, details = window.spread.labels

    def show(name):
        controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(
            title=name, artists=("Маяк",), album=album, duration_us=207000000))
        settle()
        check_card_geometry(window)
        assert title.get_text() == name and not title.get_layout().is_ellipsized()
        return window.scroll.get_height()

    short = show("Рассвет")
    footer = bounds(window.actions, window)
    # A paragraph expands the centered group until it fills the body.
    expanded = show(" ".join(["Дорога к морю"] * 30))
    assert short < expanded == window.spread.get_height()
    assert footer.get_y() < bounds(window.actions, window).get_y()
    assert details.get_text() == album
    assert not details.get_layout().is_ellipsized()
    # Longer unbroken strings still scroll all the way to the album.
    assert show("АБВ" * 260 + " 🎹 風が吹く夜") < window.spread.get_height()
    overflow = bounds(window.actions, window)
    adjustment = window.scroll.get_vadjustment()
    adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
    settle()
    assert bottom(bounds(details, window.scroll)) <= window.scroll.get_height()
    assert overflow.equal(bounds(window.actions, window))
    assert show("Рассвет") == short and adjustment.get_value() == 0
    assert footer.equal(bounds(window.actions, window))
    # Changing the text scale can cross the wide breakpoint at a fixed width.
    title.grab_focus()
    title.select_region(0, 3)
    for dpi, roomy in ((98304, True), (122880, False)):
        window.get_settings().props.gtk_xft_dpi = dpi
        settle()
        assert window.spread.has_css_class("roomy") == roomy
        assert title.get_selection_bounds() == (True, 0, 3) and window.get_focus() is title
    window._clear_selection()
    window.menu.grab_focus()
    print("Long card", short, expanded, "restored actions", footer.get_y())


def check_session(window, controller, art):
    """Real private-bus MPRIS bursts, with identical publication in both modes."""
    from tests.integration.test_mpris import player
    settings = window.get_settings()
    original = settings.props.gtk_enable_animations
    controller.changed = window._session_changed
    controller.start()
    pixels(64, 64).savev(str(art), "png", [], [])
    clock = window.get_frame_clock()
    try:
        with player("nativeburst") as send:
            until(lambda: any(s.source_id == "nativeburst" for s in controller.state.sources))
            controller.select("nativeburst")
            for animated in (True, False):
                settings.props.gtk_enable_animations = animated
                send("Утро|Маяк")
                send("Playing")
                until(lambda: window.shown.track.title == "Утро" and window.shown.status == PlaybackState.PLAYING)
                settle(80)
                shown = window.shown
                frames = []
                handler = clock.connect("after-paint", lambda _: frames.append(
                    (window.shown.track.title, window.text.get_sensitive())))
                try:
                    send("Paused")
                    until(lambda: controller.live.status == PlaybackState.PAUSED)
                    timer = window.session_timer
                    send("")
                    settle(15)
                    send("YouTube " + art.as_uri())
                    send("Playing")
                    settle(15)
                    send("Вечер|Маяк")
                    until(lambda: controller.live.track.title == "Вечер")
                    assert timer and window.session_timer == timer and window.shown is shown
                    until(lambda: window.shown == controller.live)
                    settle(50)
                    assert frames and all(title in ("Утро", "Вечер") and enabled for title, enabled in frames), frames
                    assert not window.session_timer and not window.session_frame
                    assert window.static_status.get_text() == "Играет ·"
                    print("MPRIS native burst", animated, frames, flush=True)
                finally:
                    clock.disconnect(handler)
                # Incomplete stopped starts get the same 420 ms bound in both modes.
                send("")
                send("Stopped")
                until(lambda: not window.shown.usable)
                empty = window.shown
                send("Утро")
                until(lambda: controller.live.track.title == "Утро")
                timer = window.session_timer
                settle(100)
                send("Утро|Маяк " + art.as_uri())
                send("Playing")
                settle(150)
                assert timer and window.session_timer == timer and window.shown is empty
                until(lambda: window.shown.usable)
                assert window.shown == controller.live
                print("MPRIS native incomplete start", animated, "PASS", flush=True)
        until(lambda: not any(s.source_id == "nativeburst" for s in controller.state.sources))
        controller.update("one", "Chrome", PlaybackState.STOPPED, TrackSnapshot())
        until(lambda: not window.shown.usable)
        empty = window.shown
        controller.update("one", "Chrome", PlaybackState.PLAYING, TrackSnapshot(title="Не показанный"))
        assert window.session_frame
        controller.update("one", "Chrome", PlaybackState.STOPPED, TrackSnapshot(title="Первый старт"))
        assert window.session_timer and not window.session_frame and window.shown is empty
        settle(100)
        assert window.shown is empty
        until(lambda: window.shown.track.title == "Первый старт")
        controller.update("one", "Chrome", PlaybackState.STOPPED, TrackSnapshot())
        until(lambda: not window.shown.usable)
        controller.update("one", "Chrome", PlaybackState.PAUSED, TrackSnapshot())
        grace = window.session_timer
        controller.update("one", "Chrome", PlaybackState.STOPPED, TrackSnapshot(title="Второй старт"))
        assert grace and window.session_timer != grace and not window.session_frame
        settle(150)
        assert not window.shown.usable
        until(lambda: window.shown.track.title == "Второй старт")

        # A change dispatched after timer expiry but before the GTK tick
        # must not cancel that frame and open yet another 120 ms window.
        flush = window._flush_session
        frames = []

        def at_expiry():
            flush()
            frame = window.session_frame
            for index in range(400):
                controller.update("one", "Chrome", PlaybackState.PAUSED, TrackSnapshot(title=str(index)))
                assert frame and frame == window.session_frame and not window.session_timer
            frames.append(frame)

        with patch.object(window, "_flush_session", at_expiry):
            controller.update("one", "Chrome", PlaybackState.PAUSED, TrackSnapshot(title="Смена"))
            until(lambda: frames and window.shown.track.title == "399")
        assert len(frames) == 1 and window.publication.deadline is None
        print("Fixed deadline through 400 changes before tick: PASS", flush=True)
        controller.update("one", "Chrome", PlaybackState.PLAYING, TrackSnapshot(title="Selected"))
        controller.update("bg", "Other", PlaybackState.PAUSED, TrackSnapshot(title="Initial"))
        until(lambda: window.shown.track.title == "Selected" and window.sources.get_mapped())
        settle(180)
        with patch.object(window, "add_tick_callback", wraps=window.add_tick_callback) as scheduled:
            for i in range(1000):
                controller.update("bg", "Other", PlaybackState.PAUSED, TrackSnapshot(title=str(i)))
            scheduled.assert_not_called()
        assert not window.session_timer and not window.session_frame
        controller.update("bg", "Chrome", PlaybackState.PAUSED, TrackSnapshot(title="Duplicate"))
        menu = window.player_menu

        def choice():
            return menu.get_item_attribute_value(menu.get_n_items()-1, "label", None).unpack()

        until(lambda: "Duplicate" in choice())
        with patch.object(window, "add_tick_callback", wraps=window.add_tick_callback) as scheduled:
            for i in range(1000):
                controller.update("bg", "Chrome", PlaybackState.PAUSED, TrackSnapshot(title=str(i)))
            scheduled.assert_not_called()
        window.sources.popup()
        until(lambda: window.sources.get_popover().get_mapped() and "999" in choice())
        controller.update("bg", "Chrome", PlaybackState.PAUSED, TrackSnapshot(title="Latest"))
        settle(60)
        assert "999" in choice()
        window.sources.popdown()
        until(lambda: not window.sources.get_popover().get_visible() and "Latest" in choice())
        controller.select("bg")
        until(lambda: window.shown.track.title == "Latest")
        controller.remove("bg")
        until(lambda: window.shown.track.title == "Selected" and not window.sources.get_mapped())
        print("Background metadata, duplicate player menu and selection OK", flush=True)
        controller.update("bg", "Chrome", PlaybackState.STOPPED, TrackSnapshot(title="Stopped"))
        until(lambda: window.sources.get_mapped() and "Stopped" in choice())
        window.sources.popup()
        until(lambda: window.sources.get_popover().get_mapped())
        controller.update("bg", "Chrome", PlaybackState.STOPPED, TrackSnapshot())
        settle(180)
        assert window.sources.get_popover().get_mapped() and "Stopped" in choice()
        window.sources.popdown()
        until(lambda: not window.sources.get_mapped() and menu.get_n_items() == 2)
        controller.update("bg", "Chrome", PlaybackState.STOPPED, TrackSnapshot(title="Returned"))
        until(lambda: window.sources.get_mapped() and "Returned" in choice())
        controller.remove("bg")
        until(lambda: not window.sources.get_mapped())
        print("Stopped source menu visibility and recovery OK", flush=True)
    finally:
        controller.mpris.shutdown()
        settings.props.gtk_enable_animations = original
        controller.changed = window._present
    print("Live session deadlines, native MPRIS and equal reduced-motion publication OK", flush=True)



def check_static_card(window, controller, art):
    """A playing source must not periodically invalidate an unchanged card."""
    settings = window.get_settings()
    settings.props.gtk_enable_animations = True
    track = TrackSnapshot(title="Прилив", artists=("Маяк",), artwork_uri=art.as_uri())
    controller.update("one", "Chrome", PlaybackState.PLAYING, track)
    until(lambda: window.shown.artwork)
    window.menu.grab_focus()
    settle(500)
    surface = window.get_content()
    with patch.object(surface, "painted", wraps=surface.painted) as painted:
        settle(1100)
        painted.assert_not_called()
    check_lighting(window.shown, settings.props.gtk_font_name)
    title = window.spread.labels[1]
    title.grab_focus()
    title.select_region(1, 4)
    original = window.shown
    controller.update("one", "Chrome", PlaybackState.PAUSED, track)
    until(lambda: window.waiting)
    assert window.shown is original and title.get_selection_bounds() == (True, 1, 4)
    window._clear_selection()
    until(lambda: window.shown.status == PlaybackState.PAUSED)
    controller.update("one", "Chrome", PlaybackState.PLAYING, track)
    until(lambda: window.visible_card() == controller.card)
    controller.toggle_hold(window.shown)
    assert window.shown.held
    controller.toggle_hold(window.shown)
    window.text.popup()
    until(lambda: window.locks)
    window.text.popdown()
    until(lambda: not window.locks)
    controller.remove("one")
    assert window.shown.status == PlaybackState.DISCONNECTED
    controller.update("one", "Chrome", PlaybackState.PLAYING, track)
    until(lambda: window.shown.artwork)
    previous = window.outputs
    with patch.object(dialogs, "SaveDialog") as chooser:
        window.output(replace(window.shown, track=TrackSnapshot(title="Перед скрытием")), True)
        assert previous.pending and window.saving
        window.set_visible(False)
        assert previous.closed and previous.encoder.stopped and not window.saving
        assert not previous.pending and not previous.running and "save" not in window.locks
        window.present()
        until(lambda: window.get_mapped() and window.visible_card() == controller.card)
        assert window.outputs is not previous and not window.outputs.closed
        chooser.assert_not_called()
    settings.props.gtk_enable_animations = False
    print("Static playback, selection, hold, menu and remap OK")


def check_intent(window, controller):
    settings = window.get_settings()
    # GTK normally delays keyboard activation. Do not touch the user's clipboard.
    settings.set_property("gtk-enable-animations", True)
    copied = []
    original_copy = window.copy
    window.copy = copied.append
    window.text.get_child().get_parent().grab_focus()
    settle()
    first = window.shown
    window.text.activate()
    controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="Следующий"))
    settle(450)
    assert copied == [first.track.combined_display]
    assert window.shown.track.title == "Следующий"
    controller.update("one", "Плеер", PlaybackState.PLAYING,
                      TrackSnapshot(title="А", artists=("Б",), source_uri="https://example.org/a"))
    initial = window.shown
    until(lambda: window.visible_card() == initial)
    with patch.object(dialogs, "open_uri") as open_uri:
        window.text.popup()
        settle()
        controller.update("two", "Браузер", PlaybackState.PLAYING, TrackSnapshot.from_raw(
            title="chrome-extension://example/offscreen/offscreen.html", duration_us=9000000))
        assert controller.live == initial
        controller.select("two")
        assert window.shown == initial
        open_uri.assert_not_called()
        window.activate_action("win.search", None)
        open_uri.assert_called_once_with(window, "https://www.google.com/search?q=%D0%91+%D0%90")
        window.activate_action("win.open", None)
        open_uri.assert_called_with(window, "https://example.org/a")
        window.text.popdown()
    settle()
    assert not window.image.get_sensitive() and window.source.get_text() == "Браузер"
    assert not window.text.get_sensitive() and window.formats.get_n_items() == 0
    assert not any(window.lookup_action(key).get_enabled() for key in ("search", "save", "open"))
    assert not any("example" in label.get_text() for label in window.spread.labels)

    # Hold the primary button through a live change, then release and click.
    controller.update("two", "Браузер", PlaybackState.PLAYING, TrackSnapshot(title="Нажатие"))
    until(lambda: window.visible_card().track.title == "Нажатие")
    button = window.text.get_child().get_parent()
    assert button.grab_focus()
    controller.update("two", "Браузер", PlaybackState.PLAYING, TrackSnapshot())
    until(lambda: not window.shown.usable)
    assert window.get_focus().is_ancestor(window.menu)
    controller.update("two", "Браузер", PlaybackState.PLAYING, TrackSnapshot(title="Нажатие"))
    until(lambda: window.visible_card().track.title == "Нажатие")
    assert window.get_focus().is_ancestor(window.menu)
    button.set_state_flags(Gtk.StateFlags.ACTIVE, False)
    controller.update("two", "Браузер", PlaybackState.PLAYING, TrackSnapshot(title="После"))
    button.unset_state_flags(Gtk.StateFlags.ACTIVE)
    button.emit("clicked")
    settle()
    assert copied[-1] == "Нажатие" and window.shown.track.title == "После"

    controller.update("one", "Браузер", PlaybackState.PLAYING, TrackSnapshot(title="Первый"))
    window.sources.popup()
    settle()
    assert window.sources.get_popover().get_visible()
    menu = window.player_menu
    choices = [menu.get_item_attribute_value(i, "label", None).unpack() for i in (1, 2)]
    assert all("Браузер" in choice for choice in choices) and choices[0] != choices[1]
    controller.remove("two")
    window.sources.popdown()
    settle()
    assert window.shown.track.title == "Первый" and not window.sources.get_can_target()
    window.copy = original_copy


def check_scale(window, controller, art, scale):
    """Check a real compositor scale separately from GTK text DPI."""
    surface = window.get_surface()
    until(lambda: abs(surface.get_scale() - scale) < .001)
    window.activate_action("win.about", None)
    about = window.secondary_window
    until(lambda: about.get_mapped() and abs(about.get_surface().get_scale() - scale) < .001)
    settle()
    check_signature(about)
    print(f"About signature at {about.get_surface().get_scale():.0%}, scale factor {about.get_scale_factor()}")
    about.close()
    settle()
    settings = window.get_settings()
    settings.props.gtk_xft_dpi = 96*1024
    settle()
    check_expanded(window, controller, art)
    for width, height, text in ((660, 400, 1), (440, 400, 1), (440, 480, 1),
                                (440, 400, .75), (440, 400, 2), (900, 400, 2)):
        settings.props.gtk_xft_dpi = round(96*1024*text)
        window.set_default_size(width, height)
        until(lambda: (window.get_width(), window.get_height()) == (width, height))
        settle()
        assert abs(surface.get_scale() - scale) < .001
        check_card_geometry(window)
        assert window.spread.get_height() == window.scroll.get_height()
        assert bottom(bounds(window.image, window)) <= height - INSET
        for button in window.actions.buttons:
            label = button.get_child().get_visible_child().get_last_child()
            w, h = label.get_layout().get_pixel_size()
            assert w <= label.get_width()+1 and h <= label.get_height()+1
        print(f"UI {surface.get_scale():.0%}, text {text:.0%}, {width}x{height}")
    check_track_spacing(window, controller, art)
    check_resize_frames(window, controller, art)
    check_static_wrap(window, controller, art)
    settings.props.gtk_xft_dpi = 196608
    window.set_default_size(440, 400)
    until(lambda: not window.spread.art_bounds)


def run(tmp):
    app = Adw.Application(application_id="dev.propan.Track.Diagnostic",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    controller = native_controller()
    window = MainWindow(app, controller)
    # Geometry and direct-callback checks below explicitly publish synchronously.
    # check_session separately uses the real scheduling adapter and both motion modes.
    controller.changed = window._present
    settings = Gtk.Settings.get_default()
    settings.set_property("gtk-enable-animations", False)
    settings.set_property("gtk-xft-dpi", 122880)
    window.present()
    settle()
    # A cold compositor can map the header before its first allocation
    # even at 100%. Still require the full title on the first real layout.
    until(lambda: window.brand.get_width() > 0)
    contrast = Adw.StyleManager.get_default().get_high_contrast()
    print(Gdk.Display.get_default().get_name(), "contrast", contrast)
    assert contrast == (os.environ.get("ADW_DEBUG_HIGH_CONTRAST") == "1")
    assert (window.get_width(), window.get_height()) == (660, 400)
    assert window.get_size_request() == (440, 400)
    assert not window.image.get_sensitive()
    if args.locale:
        from tests.gui_languages import check_language
        try:
            check_language(window, controller, tmp, check_card_geometry)
        finally:
            window.close()
            controller.shutdown()
        return
    assert window.spread.labels[1].get_text() == "Ничего не играет"
    check_card_geometry(window)
    if args.about_copy:
        from tests.gui_about import check_about_copy
        try:
            check_about_copy(window, controller)
        finally:
            window.close()
            controller.shutdown()
        return
    initial_focus = window.get_focus()
    controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="Первая"))
    settle()
    assert window.get_focus() == initial_focus and window.text.get_sensitive()
    art = tmp / "cover.png"
    if args.composition:
        check_composition_contract(window, controller, art)
        window.close()
        controller.shutdown()
        return
    if args.input:
        from tests.gui_input import check_capture, check_playback_comparison, check_shortcut_input, check_text_sharing
        evidence = os.environ.get("TRACK_TEST_EVIDENCE")
        check_text_sharing(window, controller)
        check_playback_comparison(window, controller, evidence)
        check_capture(window, controller, evidence)
        check_shortcut_input(window, evidence)
        window.close()
        controller.shutdown()
        return
    if args.scale is not None:
        check_scale(window, controller, art, args.scale)
        window.close()
        controller.shutdown()
        return
    stable_view(window, controller, art)
    check_expanded(window, controller, art)
    check_about(window)
    check_shortcut(window)
    check_resize(window, controller)
    check_small_drags(window, controller, art)
    check_centering(window, controller, art)
    check_composition_contract(window, controller, art)
    check_track_spacing(window, controller, art)
    check_resize_frames(window, controller, art)
    check_static_wrap(window, controller, art)
    check_text_targets(window, controller, art)
    check_long_card(window, controller)
    check_reflow(window, controller)
    settings.props.gtk_xft_dpi = 98304
    window.set_default_size(660, 400)
    until(lambda: (window.get_width(), window.get_height()) == (660, 400))
    settle()
    stable_view(window, controller, art)
    check_about(window)
    check_shortcut(window)
    check_resize(window, controller)
    window.set_default_size(744, 446)
    until(lambda: (window.get_width(), window.get_height()) == (744, 446))
    stable_view(window, controller, art)
    track = check_sizes(window, controller, art)
    check_focus(window, controller, track)
    check_export(window)
    check_save(window, tmp)
    check_session(window, controller, art)
    check_static_card(window, controller, art)
    check_intent(window, controller)
    from tests.gui_input import check_capture, check_playback_comparison, check_shortcut_input, check_text_sharing
    evidence = os.environ.get("TRACK_TEST_EVIDENCE")
    evidence = Path(evidence) / ("contrast" if contrast else "normal") if evidence else None
    check_text_sharing(window, controller)
    check_playback_comparison(window, controller, evidence)
    check_capture(window, controller, evidence)
    check_shortcut_input(window, evidence)
    # Close with an uncached PNG. The last A/B disc can
    # match the previous copy (including its tone) and publish synchronously.
    controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="Финал"))
    until(lambda: window.visible_card() == controller.card)
    target = Gio.File.new_for_path(str(art))
    with patch.object(dialogs, "publish") as publish, \
            patch.object(Gtk.FileLauncher, "launch") as launch, \
            patch.object(target, "query_info_finish", wraps=target.query_info_finish) as checked:
        window.output(window.shown, False)
        assert window.outputs.pending
        window.feedback("Сохранено", saved_file=target)
        window.open_button.emit("clicked")  # Query pending until the main loop resumes.
        toast = window.toast
        window.activate_action("win.shortcut", None)
        secondary = window.secondary_window
        window.close()
        controller.shutdown()
        until(lambda: checked.called)
        settle(700)
        assert not secondary.get_mapped() and window.secondary_window is None
        assert window.cancel.is_cancelled() and window.outputs.closed and window.outputs.encoder.stopped
        assert not window.get_mapped() and window.toast is toast and window.saved_file is None
        launch.assert_not_called()
        publish.assert_not_called()


if __name__ == "__main__":
    if not Gdk.Display.get_default():
        raise SystemExit("HELD no usable GTK display")
    errors = []
    with patch.object(sys, "excepthook", lambda _, exc, tb: errors.append(exc)):
        with profile as folder:
            run(Path(folder))
    if errors:
        raise ExceptionGroup("GTK callbacks failed", errors)
    print("About copy complete" if args.about_copy else "GUI complete")
