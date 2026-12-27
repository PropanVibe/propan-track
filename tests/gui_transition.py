"""Keyboard focus loss and independent, on-screen checks on the nested display."""

from hashlib import sha256
import os
from unittest.mock import patch

from propan_track.core.models import PlaybackState as P, TrackSnapshot as T
from propan_track.ui.render import compose
from propan_track.ui.window import MainWindow
from tests.gui_input import point, read_clipboard, read_png, title_point
from tests.native import XTest, native_controller, settle, until
from gi.repository import Adw, Gio, Gtk


def check_focus(window, controller, x, before_return):
    button = window.text.get_child().get_parent()

    def copy(title):
        assert button.grab_focus()
        x.tap(36)  # Return
        until(lambda: read_clipboard(window) == title and not window.locks)

    controller.update('one', 'Player', P.PLAYING, T('A'))
    until(lambda: window.visible_card() == controller.live)
    assert window.copy_plain_text('pending')
    # Ctrl+C on a button has no selection. First put A on the clipboard.
    copy('A')
    x.key(37)
    x.key(54)
    until(lambda: any(isinstance(owner, Gtk.EventControllerKey) for owner in window.locks))
    second = Adw.Window(application=window.get_application(), transient_for=window, modal=True)
    second.present()
    until(lambda: second.is_active() and not window.is_active())
    x.key(54, False)
    x.key(37, False)
    settle()
    if before_return:
        controller.update('one', 'Player', P.PLAYING, T('B'))
    second.close()
    until(window.is_active)
    if not before_return:
        controller.update('one', 'Player', P.PLAYING, T('B'))
    settle(500)
    visible = window.visible_card()
    print('Focus B before return' if before_return else 'Focus B after return',
          len(window.locks), controller.live.track.title,
          window.shown.track.title, visible.track.title, read_clipboard(window))
    assert controller.live.track.title == 'B' and not window.locks
    assert visible == window.shown == controller.live and window.spread.labels[1].get_text() == 'B'
    assert read_clipboard(window) == 'A'
    copy('B')


def check_pixels(window, controller, x):
    """Identify the title from Xvfb at press dispatch, independently of GTK frame labels."""
    window._native_test = x
    window.maximize()
    until(lambda: window.is_maximized() and window.get_width() == x.size[0])
    tracks = [T('AAAAAA'), T('BBBBBB')]
    tone = (.41, .42)

    def publish(track):
        with patch('propan_track.application.choice', return_value=tone):
            controller.update('one', 'Player', P.PLAYING, track)

    def prepare(track):
        publish(track)
        until(lambda: window.visible_card() == controller.live and not window.locks)
        settle(280)
        assert window.spread.labels[1].get_text() == track.title

    prepare(tracks[0])
    tx, ty = title_point(window)
    region = round(tx)-80, round(ty)-20, 160, 40

    def sample():
        return x.frame(region)[3][1::4]  # Green channel, confined to the glyphs.

    def distance(a, b):
        return sum(abs(l-r) for l, r in zip(a, b))

    presses = []
    observer = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
    observer.connect('pressed', lambda *_: presses.append(sample()))
    window.add_controller(observer)

    def click(png):
        presses.clear()
        x.button()
        x.button(False)
        until(lambda: presses)
        if png:
            until(lambda: window.get_clipboard().get_formats().contain_mime_type('image/png'))
            value = sha256(read_png(window)).hexdigest()
        else:
            until(lambda: read_clipboard(window) != 'pending')
            value = read_clipboard(window)
        assert len(presses) == 1
        return presses[0], value

    try:
        for kind, button in [('text', window.text), ('png', window.image)]:
            png = kind == 'png'
            x.point(*point(window, button.get_child().get_parent()))
            frames, values = [], []
            for track in tracks:
                prepare(track)
                assert window.copy_plain_text('pending')
                stable = sample()
                frame, value = click(png)
                assert frame == stable
                expected = track.combined_display
                if png:
                    texture, _ = compose(track, None, tone, window.get_settings().props.gtk_font_name)
                    expected = sha256(texture.save_to_png_bytes().get_data()).hexdigest()
                assert value == expected, (kind, track.title, value, expected)
                frames.append(frame)
                values.append(value)
                print('Reference', kind, track.title, sha256(frame).hexdigest(), value)

            unit = distance(*frames)
            assert unit > 50000 and values[0] != values[1]
            seen = set()
            for delay in (0, 10, 20, 40, 60, 100):
                prepare(tracks[0])
                assert window.copy_plain_text('pending')
                publish(tracks[1])
                if delay:
                    settle(delay)
                frame, value = click(png)
                scores = [distance(frame, ref)/unit for ref in frames]
                assert min(scores) < .03 and max(scores) > .97, (kind, delay, scores)
                index = scores.index(min(scores))
                print('Pixels', kind, delay, scores, tracks[index].title, value)
                assert value == values[index], (kind, scores, value, values[index])
                seen.add(index)
            assert seen == {0, 1}, (kind, seen)
    finally:
        window.remove_controller(observer)
        del window._native_test


def run():
    x = XTest()
    app = Adw.Application(application_id='dev.propan.Track.Diagnostic', flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    controller = native_controller()
    window = MainWindow(app, controller)
    window.get_settings().props.gtk_enable_animations = False
    window.present()
    try:
        until(window.is_active)
        assert Adw.StyleManager.get_default().get_high_contrast() == (os.getenv('ADW_DEBUG_HIGH_CONTRAST') == '1')
        for before in (False, True):
            check_focus(window, controller, x, before)
        check_pixels(window, controller, x)
    finally:
        window.close()
        controller.shutdown()
        x.close()
    print('Native transitions complete')


if __name__ == '__main__':
    run()
