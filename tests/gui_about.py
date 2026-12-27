"""Native About layout, project links and clipboard ordering on private Wayland."""

import subprocess
import sys
from time import monotonic
from unittest.mock import patch

from tests.native import XTest, require_test_display, settle, until
from propan_track import __version__
from propan_track.core.models import PlaybackState, TrackSnapshot
from propan_track.ui import dialogs
from tests.gui_input import point, read_clipboard, walk
from gi.repository import Gdk, GLib, Gtk


SOURCE = "https://source.invalid/track"
SUPPORT = "https://support.invalid/project"


def check_signature(dialog, links=None):
    from tests import locale_labels as labels
    if links is None:
        links = [labels.SOURCE_CODE]
    from propan_track.ui.geometry import COMPACT, GROUP, RELATED

    def rect(widget):
        ok, box = widget.compute_bounds(dialog)
        assert ok
        return box

    developer, = [w for w in walk(dialog) if isinstance(w, Gtk.Label) and w.get_text() == labels.DEVELOPER]
    row = developer.get_parent()
    group = row.get_last_child()
    wing, brand = group
    assert brand.get_text() == "PropanVibe" and brand.has_css_class("about-value")
    assert brand.get_layout().get_line_count() == 1 and not brand.get_layout().is_ellipsized()
    assert not any(w.get_focusable() for w in walk(group))
    assert wing.get_accessible_role() == Gtk.AccessibleRole.PRESENTATION
    assert wing.get_paintable().is_symbolic()
    assert wing.get_paintable().get_file().get_path() == str(dialogs.WING)
    assert wing.get_width() == wing.get_height() == 20
    assert rect(brand).get_x() - rect(wing).get_x() == 20 + COMPACT
    assert abs(rect(wing).get_center().y - rect(brand).get_center().y) <= 1
    details = row.get_parent()
    left, right = rect(developer), rect(group)
    assert rect(details).get_x() + details.get_width() - right.get_x() - right.get_width() == GROUP
    if left.get_width() + RELATED + right.get_width() <= row.get_width():
        assert left.get_y() == right.get_y()
        assert right.get_x() >= left.get_x() + left.get_width() + RELATED
    else:
        assert right.get_y() == left.get_y() + left.get_height() + COMPACT
    scroll = details.get_ancestor(Gtk.ScrolledWindow)
    adj = scroll.get_hadjustment()
    assert adj.get_upper() <= adj.get_page_size() + 1
    actions = details.get_next_sibling()
    if not links:
        assert actions is None
        return []
    assert actions.get_next_sibling() is None and actions.has_css_class("card")
    assert rect(actions).get_y() == rect(details).get_y() + details.get_height() + GROUP
    items = list(actions)
    assert len(items) == 2 * len(links) - 1
    assert all(isinstance(w, Gtk.Separator) for w in items[1::2])
    for button, title in zip(items[::2], links):
        assert isinstance(button, Gtk.Button) and button.get_focusable() and button.get_mapped()
        label, icon = button.get_child()
        assert label.get_text() == title and not label.get_layout().is_ellipsized()
        assert label.get_layout().get_pixel_size()[0] <= label.get_width() + 1
        assert icon.get_icon_name() == "adw-external-link-symbolic"
        assert Gtk.IconTheme.get_for_display(dialog.get_display()).has_icon(icon.get_icon_name())
        assert not icon.get_focusable() and icon.get_accessible_role() == Gtk.AccessibleRole.PRESENTATION
    return items[::2]


def check_project_links(window, x):
    from tests import locale_labels as labels
    calls = []

    def launch(launcher, parent, cancel, finish):
        calls.append((launcher.get_uri(), parent, cancel, finish, launcher))

    def tab(target, reverse=False):
        if reverse:
            x.key(50)
        x.tap(23)
        if reverse:
            x.key(50, False)
        until(lambda: dialog.get_focus() is target)
        if target is not close:
            until(lambda: scroll.compute_bounds(dialog)[1].contains_rect(target.compute_bounds(dialog)[1]))

    def escape():
        x.tap(9)
        until(lambda: window.secondary_window is None and window.is_active())
        assert window.get_focus().is_ancestor(window.menu)

    with patch.object(Gtk.UriLauncher, "launch", launch):
        for source, support in ((dialogs.SOURCE_URL, dialogs.SUPPORT_URL),
                                ("", ""), (SOURCE, ""), ("", SUPPORT), (SOURCE, SUPPORT),
                                ("http://bad.invalid", "https://user@bad.invalid")):
            urls = [url for url in (source, support) if url in (dialogs.SOURCE_URL, SOURCE, SUPPORT)]
            titles = [labels.SUPPORT if url == SUPPORT else labels.SOURCE_CODE for url in urls]
            calls.clear()
            with patch.multiple(dialogs, SOURCE_URL=source, SUPPORT_URL=support):
                window.activate_action("win.about", None)
            dialog = window.secondary_window
            until(dialog.is_active)
            settle()
            close = dialog.get_focus()
            assert close.get_action_name() == "window.close"
            buttons = check_signature(dialog, titles)
            scroll, = (w for w in walk(dialog) if isinstance(w, Gtk.ScrolledWindow))
            version, = (w for w in walk(scroll) if isinstance(w, Gtk.Label) and w.get_selectable())
            order = [close, version, version.get_next_sibling(), *buttons]
            for target in order[1:]:
                tab(target)
            tab(close)
            for target in reversed(order):
                tab(target, True)
            assert not calls
            for button, url in zip(buttons, urls):
                button.grab_focus()
                for key in (36, 65, None):
                    calls.clear()
                    if key:
                        x.tap(key)
                    else:
                        box = button.compute_bounds(dialog)[1]
                        x.click((x.size[0] - dialog.get_width()) // 2 + box.get_x() + 4,
                                (x.size[1] - dialog.get_height()) // 2 + 16 + box.get_center().y)
                    until(lambda: calls)
                    settle(100)
                    (actual, parent, cancel, finish, launcher), = calls
                    assert actual == url and parent is dialog and not cancel.is_cancelled()
                    with patch.object(launcher, "launch_finish", return_value=True):
                        finish(launcher, None)
            if len(buttons) == 2:
                window.get_settings().props.gtk_xft_dpi = 196608
                dialog.set_default_size(360, 340)
                until(lambda: (dialog.get_width(), dialog.get_height()) == (360, 340))
                settle()
                check_signature(dialog, titles)
                close.grab_focus()
                for target in order[1:]:
                    tab(target)
                assert scroll.get_vadjustment().get_value() > 0
                for target in reversed(order[:-1]):
                    tab(target, True)
                tab(buttons[-1], True)
                calls.clear()
                x.tap(65)
                until(lambda: calls)
                (_, _, cancel, finish, launcher), = calls
                with patch.object(launcher, "launch_finish", side_effect=GLib.Error("private")):
                    finish(launcher, None)
                until(lambda: dialog.get_visible_dialog())
                alert = dialog.get_visible_dialog()
                assert alert.get_heading() == "Не удалось открыть браузер"
                alert.close()
                until(lambda: not dialog.get_visible_dialog())
                calls.clear()
                x.tap(65)
                until(lambda: calls)
                (_, _, cancel, finish, launcher), = calls
                escape()
                assert cancel.is_cancelled()
                window.get_settings().props.gtk_xft_dpi = 122880
                window.activate_action("win.about", None)
                reopened = window.secondary_window
                until(reopened.is_active)
                with patch.object(launcher, "launch_finish", side_effect=GLib.Error("late")), \
                        patch.object(dialogs.Adw.AlertDialog, "present") as present:
                    finish(launcher, None)
                    present.assert_not_called()
                assert not reopened.get_visible_dialog()
            escape()
            print("Native About links: PASS", source, support, titles)


def check_about_copy(window, controller):
    def tap(key):
        x.tap(key)
        settle(80)

    def open_about():
        window.activate_action("win.about", None)
        dialog = window.secondary_window
        until(dialog.is_active)
        tap(23)
        assert dialog.get_focus().get_text() == __version__
        button = dialog.get_focus().get_next_sibling()
        assert button.get_icon_name() == "edit-copy-symbolic"
        assert not button.has_css_class("version-copied")
        return dialog

    def close_about():
        tap(9)
        until(lambda: window.secondary_window is None and window.is_active())
        assert window.get_focus().is_ancestor(window.menu)

    def check_client(expected):
        with subprocess.Popen([sys.executable, "-EB", "-m", "tests.gui_about"],
                              stdout=subprocess.PIPE) as reader:
            try:
                until(lambda: reader.poll() is not None, timeout=8)
                assert reader.returncode == 0
                assert reader.stdout.read() == expected.encode()
            finally:
                if reader.poll() is None:
                    reader.kill()
        until(dialog.is_active)

    x = XTest()
    try:
        assert not window.shown.usable
        check_project_links(window, x)
        dialog = open_about()
        tap(23)
        button = dialog.get_focus()
        assert button.get_icon_name() == "edit-copy-symbolic"
        assert button.has_visible_focus()
        x.key(50)  # Shift+Tab back through the label to the close button.
        tap(23)
        assert dialog.get_focus().get_text() == __version__
        tap(23)
        x.key(50, False)
        assert dialog.get_focus().get_action_name() == "window.close"
        tap(23)
        tap(23)
        assert dialog.get_focus() is button and button.has_visible_focus()
        size = dialog.get_width(), dialog.get_height()
        version = button.get_prev_sibling()
        original = [w.compute_bounds(dialog)[1] for w in (version, button)]
        center = original[1].get_center()
        # Nested GNOME centers the modal in the work area below the panel.
        px = round((x.size[0] - size[0]) / 2 + center.x)
        py = round((x.size[1] - size[1]) / 2 + 16 + center.y)

        def green():
            raw = x.frame((px - 9, py - 9, 18, 18))[3]
            return sum(g > max(r, b) + 20 for b, g, r in zip(raw[::4], raw[1::4], raw[2::4])) > 12

        def check_layout():
            assert dialog.get_focus() is button and (dialog.get_width(), dialog.get_height()) == size
            for w, rect in zip((version, button), original):
                assert w.compute_bounds(dialog)[1].equal(rect)
            assert not any(w.has_css_class("osd") or (isinstance(w, Gtk.Label) and
                           w.get_text() in ("Версия скопирована", "Не удалось скопировать версию."))
                           for w in walk(dialog))
            for action in (window.text, window.image):
                assert action.get_child().get_visible_child_name() == "normal"

        def succeed(key=None):
            button.get_clipboard().set_content(Gdk.ContentProvider.new_for_value("before"))
            with patch.object(window, "_announce", wraps=window._announce) as announce:
                if key:
                    x.tap(key)
                else:
                    x.click(px, py)
                until(lambda: announce.called)
                start = monotonic()
                announce.assert_called_once_with("Версия скопирована")
            assert read_clipboard(dialog) == __version__
            assert button.get_icon_name() == "object-select-symbolic"
            assert button.has_css_class("version-copied") and button.get_sensitive()
            assert button.get_tooltip_text() == "Копировать версию"
            until(green)
            check_layout()
            return start

        assert not green()
        succeed(36)  # Enter
        first = succeed(65)  # Space
        until(lambda: monotonic() >= first + 0.75)
        second = succeed()
        assert second < first + 1.55
        until(lambda: monotonic() >= first + 1.65)
        assert button.get_icon_name() == "object-select-symbolic" and green()
        until(lambda: button.get_icon_name() == "edit-copy-symbolic")
        elapsed = monotonic() - second
        assert 1.50 <= elapsed < 2.0, elapsed
        until(lambda: not green())
        assert not button.has_css_class("version-copied")
        check_layout()
        print("Green frame, repeat interval and reset (s)", second - first, elapsed)
        x.point(10, 10)
        succeed(65)
        for failure in (False, GLib.Error("private diagnostic")):
            with patch.object(Gdk.Clipboard, "set_content", return_value=False,
                              side_effect=failure or None), patch.object(window, "_announce") as announce:
                x.tap(36)
                until(lambda: button.get_icon_name() == "dialog-warning-symbolic")
                message = "Не удалось скопировать версию."
                announce.assert_called_once_with(message)
                assert button.get_tooltip_text() == message
                assert not button.has_css_class("version-copied")
                until(lambda: not green())
                check_layout()
            if failure:
                until(lambda: button.get_icon_name() == "edit-copy-symbolic")
                assert button.get_tooltip_text() == "Копировать версию"
            succeed(65)
        close_about()
        assert button.get_icon_name() == "edit-copy-symbolic" and not button.has_css_class("version-copied")
        dialog = open_about()
        button = dialog.get_focus().get_next_sibling()
        button.emit("clicked")
        assert button.has_css_class("version-copied")
        dialog.set_visible(False)
        assert button.get_icon_name() == "edit-copy-symbolic" and not button.has_css_class("version-copied")
        dialog.present()
        until(dialog.is_active)
        close_about()

        controller.update("one", "Player", PlaybackState.PLAYING, TrackSnapshot(title="Трек"))
        until(lambda: window.shown.usable)
        encoder = window.outputs.encoder
        prepare = encoder.prepare
        for selection in (False, True):
            delayed = []
            card = window.shown
            # Hold the real encoded PNG at the last callback before delivery.
            def hold(key, done):
                prepare(key, lambda output: delayed.append((done, output)))

            with patch.object(encoder, "prepare", hold):
                window.output(card, False)
                if not selection:
                    window.output(card, True)
                until(lambda: delayed)
                done, output = delayed.pop()
                assert output.png.get_data().startswith(b"\x89PNG")
                dialog = open_about()
                if selection:
                    dialog.get_focus().select_region(0, 3)
                    x.key(37)
                    tap(54)  # Ctrl+C on a substring of the native label.
                    x.key(37, False)
                    expected = __version__[:3]
                    assert dialog.get_focus().get_next_sibling().get_icon_name() == "edit-copy-symbolic"
                else:
                    tap(23)
                    tap(36)
                    expected = __version__
                until(lambda: window.outputs.copy is None)
                assert bool(window.outputs.save) == (not selection)
                with patch.object(dialogs, "SaveDialog") as save:
                    done(output)
                    if not selection:
                        save.assert_called_once_with(window, card, output, artwork=False)
                        window.saved()
                assert not window.outputs.pending
                assert window.image.get_child().get_visible_child_name() == "normal"
                check_client(expected)
                print("About late PNG, separate client", repr(expected), "save", save.called)
                close_about()
        window._native_test = x
        window.maximize()
        until(lambda: window.is_maximized() and window.get_width() == x.size[0])
        until(lambda: window.visible_card() == controller.card)
        x.click(*point(window, window.text.get_child().get_parent()))
        until(lambda: read_clipboard(window) == "Трек")
        print("Track text after About via native click: PASS")
        controller.update("one", "Player", PlaybackState.STOPPED, TrackSnapshot())
        controller.remove("one")
        until(lambda: not window.shown.usable)
        print("Native About copy: PASS")
    finally:
        x.close()


if __name__ == "__main__":
    require_test_display()
    reader = Gtk.Window(title="Clipboard reader")
    reader.present()
    until(reader.is_active)
    sys.stdout.buffer.write(read_clipboard(reader).encode())
    reader.close()
