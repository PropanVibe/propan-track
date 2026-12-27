"""Read the real GTK accessibility tree from another process on a private bus."""

import os
import subprocess
import sys
import weakref
from unittest.mock import patch

from tests import locale_labels as labels
from tests.locale_labels import ALBUM, ARTIST, BACK, CARD, COPY, EDIT, PLAY, TITLE, TRACK
from tests.native import require_test_display, settle, until


def inspect_window(pid, phase):
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    def children(node):
        for i in range(node.get_child_count()):
            yield node.get_child_at_index(i)

    def walk(node):
        yield node
        for child in children(node):
            yield from walk(child)

    Atspi.init()
    app = next(a for a in children(Atspi.get_desktop(0)) if a.get_process_id() == pid)
    nodes = list(walk(app))
    role = Atspi.Role

    def find(kind, name):
        matches = [n for n in nodes if n.get_role() == kind and n.get_name() == name]
        assert len(matches) == 1, (phase, kind, name)
        return matches[0]

    def field(value, description):
        label = find(role.LABEL, value)
        assert label.get_description() == description
        assert Atspi.Text.get_text(label, 0, -1) == value
        return label

    if phase.startswith("about"):
        from propan_track import __version__
        for value in (labels.SLOGAN, labels.DEVELOPER, "PropanVibe", __version__):
            assert Atspi.Text.get_text(find(role.LABEL, value), 0, -1) == value
        assert sum(n.get_name() == "PropanVibe" for n in nodes) == 1
        assert not any(n.get_name() == "Propan" for n in nodes)
        brand = find(role.LABEL, "PropanVibe")
        assert not brand.get_state_set().contains(Atspi.StateType.FOCUSABLE)
        assert not any(n.get_role() == role.IMAGE for n in walk(brand.get_parent()))
        expected = [title for key, title in (("source", labels.SOURCE_CODE), ("support", labels.SUPPORT))
                    if key in phase or (phase == "about" and key == "source")]
        actual = [n.get_name() for n in nodes if n.get_role() == role.PUSH_BUTTON
                  and n.get_name() in (labels.SOURCE_CODE, labels.SUPPORT)]
        assert actual == expected, (actual, expected)
        for title in (labels.SOURCE_CODE, labels.SUPPORT):
            if title in expected:
                assert find(role.PUSH_BUTTON, title).get_state_set().contains(Atspi.StateType.FOCUSABLE)
            else:
                assert not any(n.get_name() == title for n in nodes)
        print("AT-SPI PropanVibe × 1, actions", actual, flush=True)
        if phase != "about":
            return
        button = find(role.PUSH_BUTTON, labels.VERSION_COPY)
        assert button.get_state_set().contains(Atspi.StateType.FOCUSED)
        messages = []

        def announced(event, _):
            if event.source.get_process_id() == pid:
                messages.append(event.any_data)

        listener = Atspi.EventListener.new(announced, None)
        assert listener.register("object:announcement")
        try:
            assert Atspi.Action.do_action(button, 0)
            until(lambda: messages)
            assert messages == [labels.VERSION_DONE], messages
            print("AT-SPI announcement", messages, flush=True)
            button.clear_cache()
            assert button.get_role() == role.PUSH_BUTTON and button.get_name() == labels.VERSION_COPY
            assert button.get_state_set().contains(Atspi.StateType.FOCUSED)
            assert not any(n.get_name() == labels.VERSION_DONE for n in walk(app))
        finally:
            listener.deregister("object:announcement")
        return

    if phase == "editor":
        find(role.DIALOG, EDIT)
        for label, value in ((TITLE, "Рассвет"), (ARTIST, "Маяк"), (ALBUM, "Берег")):
            find(role.LIST_ITEM, label)
            entry = find(role.TEXT, label)
            assert Atspi.Text.get_text(entry, 0, -1) == value
            assert entry.get_state_set().contains(Atspi.StateType.EDITABLE)
            assert entry.get_state_set().contains(Atspi.StateType.MULTI_LINE) == (label == TITLE)
        return

    text = find(role.PUSH_BUTTON, COPY)
    image = find(role.PUSH_BUTTON, CARD)
    assert text.get_description() == labels.TEXT_DESCRIPTION
    assert image.get_description() == labels.IMAGE_DESCRIPTION
    assert image.get_state_set().contains(Atspi.StateType.BUSY) == (phase == "busy")
    for part in (text, image, find(role.TOGGLE_BUTTON, labels.IMAGE_MENU),
                 find(role.TOGGLE_BUTTON, labels.TEXT_MENU)):
        assert part.get_state_set().contains(Atspi.StateType.SENSITIVE) == (phase != "empty")
    if phase == "empty":
        field(labels.EMPTY, labels.SOURCE)
        find(role.GROUPING, labels.SOURCE_STATUS)
        return
    assert find(role.GROUPING, labels.TRACK_CARD).get_description() == labels.NO_COVER
    field("Маяк", ARTIST)
    if phase == "edited":
        field("Вечер", TRACK)
        field("3:25", labels.DURATION)
        assert not any(n.get_name() == "Рассвет" for n in nodes)
    else:
        title = field("Рассвет", TRACK)
        if phase == "selection":
            assert Atspi.Text.get_n_selections(title) == 1
            selection = Atspi.Text.get_selection(title, 0)
            assert (selection.start_offset, selection.end_offset) == (0, 3)
            field(labels.SELECTED, "Плеер")
        field("Берег", ALBUM)
    if phase == "busy":
        field("Плеер", PLAY)
    else:
        find(role.PUSH_BUTTON, BACK)
        assert not any(n.get_name() == "Следующий" for n in nodes)


def run():
    from propan_track.core.models import PlaybackState, TrackSnapshot
    from propan_track.ui.window import MainWindow
    from gi.repository import Adw, Gio

    def check(phase):
        settle()
        with subprocess.Popen([sys.executable, "-EB", "-m", "tests.gui_atspi",
                               str(os.getpid()), phase]) as reader:
            try:
                until(lambda: reader.poll() is not None, timeout=8)
                assert reader.returncode == 0, phase
            finally:
                if reader.poll() is None:
                    reader.kill()
        print("AT-SPI", phase)

    app = Adw.Application(application_id="dev.propan.Track.Diagnostic",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    from tests.native import native_controller
    controller = native_controller()
    window = MainWindow(app, controller)
    window.get_settings().props.gtk_enable_animations = False
    window.present()
    try:
        check("empty")
        from gi.repository import Gtk
        window.activate_action("win.about", None)
        about = window.secondary_window
        until(about.is_active)
        for _ in range(2):
            assert about.child_focus(Gtk.DirectionType.TAB_FORWARD)
        check("about")
        about.close()
        until(window.is_active)
        from tests import gui_about
        from propan_track.ui import dialogs
        for mode in ("none", "source", "support", "source-support"):
            with patch.multiple(dialogs, SOURCE_URL=gui_about.SOURCE if "source" in mode else "",
                                SUPPORT_URL=gui_about.SUPPORT if "support" in mode else ""):
                window.activate_action("win.about", None)
            until(window.secondary_window.is_active)
            check("about-" + mode)
            window.secondary_window.close()
            until(window.is_active)
        track = TrackSnapshot(title="Рассвет", artists=("Маяк",), album="Берег", duration_us=205000000)
        controller.update("one", "Плеер", PlaybackState.PLAYING, track)
        until(lambda: window.shown.track == controller.card.track)
        window.image.get_child().state("busy")
        check("busy")
        window.image.get_child().state("normal")
        window.activate_action("win.edit", None)
        check("editor")
        # Change scale while the old dialog can still be animating out.
        editor = weakref.ref(window.get_visible_dialog())
        window.get_visible_dialog().close()
        until(lambda: not window.get_visible_dialog())
        title = window.spread.labels[1]
        title.grab_focus()
        title.select_region(0, 3)
        controller.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="Следующий"))
        window.get_settings().props.gtk_xft_dpi = 2*96*1024
        window.set_default_size(440, 400)
        check("selection")
        until(lambda: editor() is None)
        controller.edit(window.shown, "Вечер", "Маяк", "")
        check("edited")
    finally:
        window.close()
        controller.shutdown()
    print("AT-SPI complete")


if __name__ == "__main__":
    require_test_display()
    if len(sys.argv) == 1:
        run()
    else:
        inspect_window(int(sys.argv[1]), sys.argv[2])
