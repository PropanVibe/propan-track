"""Real XTest input through nested GNOME; no clicked/key callback invocation."""

import json
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from time import monotonic
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk, Pango

from propan_track.core.models import PlaybackState as P, TrackSnapshot as T
from propan_track.ui import dialogs
from tests.native import XTest, pixels, settle, until


def walk(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from walk(child)
        child = child.get_next_sibling()


def point(window, widget, x_fraction=.5):
    native = widget.get_native()
    ok, box = widget.compute_bounds(native)
    assert ok
    # All capture tests maximize the toplevel on the fixed Xvfb output. GTK
    # allocates the work area below the Shell panel; there is no CSD offset.
    display_h = window._native_test.size[1]
    sx, sy = native.get_surface_transform()
    x, y = box.get_x()+box.get_width()*x_fraction-sx, box.get_center().y-sy
    if isinstance(widget, Gtk.Label):
        logical = widget.get_layout().get_pixel_extents()[1]
        left, top = widget.get_layout_offsets()
        x = box.get_x()+left+logical.x+logical.width*x_fraction-sx
        y = box.get_y()+top+logical.y+logical.height/2-sy
    surface = native.get_surface()
    while isinstance(surface, Gdk.Popup):
        x += surface.get_position_x()
        y += surface.get_position_y()
        surface = surface.get_parent()
    return x, y+display_h-window.get_height()


def identity(card):
    return [card.track.source_id, card.track.title, list(card.track.artists),
            bool(card.artwork), list(card.tone), card.track.source_name, card.track.artwork_uri]


def title_point(window):
    label = window.spread.labels[1]
    ok, box = label.compute_bounds(window)
    assert ok
    left, top = label.get_layout_offsets()
    rect = label.get_layout().index_to_pos(len(label.get_text()[:2].encode()))
    return (box.get_x()+left+(rect.x+abs(rect.width)/2)/Pango.SCALE,
            box.get_y()+top+(rect.y+rect.height/2)/Pango.SCALE+window._native_test.size[1]-window.get_height())


def read_clipboard(window):
    result = []
    window.get_clipboard().read_text_async(None, lambda obj, res: result.append(obj.read_text_finish(res)))
    until(lambda: result)
    return result[0]


def read_png(window):
    result, pieces = [], []

    def chunk(stream, pending):
        data = stream.read_bytes_finish(pending).get_data()
        if data:
            pieces.append(data)
            stream.read_bytes_async(65536, GLib.PRIORITY_DEFAULT, None, chunk)
        else:
            stream.close(None)
            result.append(b''.join(pieces))

    def opened(clipboard, pending):
        stream, mime = clipboard.read_finish(pending)
        assert mime == 'image/png'
        stream.read_bytes_async(65536, GLib.PRIORITY_DEFAULT, None, chunk)

    window.get_clipboard().read_async(['image/png'], GLib.PRIORITY_DEFAULT, None, opened)
    until(lambda: result)
    return result[0]


def check_text_sharing(window, controller):
    """Native menu/selection input and exact clipboard text on the private display."""
    x = XTest()
    window._native_test = x
    prior_changed = controller.changed
    controller.changed = window._session_changed
    settings = window.get_settings()
    prior_dpi = settings.props.gtk_xft_dpi
    settings.props.gtk_xft_dpi = 96*1024
    url = 'https://example.org/song'
    text = 'Маяк — Ночь'
    linked = {'Текст со ссылкой': text+'\n'+url, 'Копировать ссылку': url}
    cases = (
        ('spotify-single', T(title='МАЯК — Ночь', artists=('Маяк', 'МАЯК'), album='НОЧЬ',
                             source_uri=url), text, linked),
        ('browser', T(title='Маяк — Ночь', artists=('Маяк',), source_uri=url), text, linked),
        ('local-player', T(title='Ночь', artists=('Маяк',), album='Берег',
                           source_uri='file:///music/song.flac'), text, {}),
        ('missing-url', T(title='Ночь', artists=('Маяк',)), text, {}),
        ('single', T(title='Ночь', album='ноЧЬ'), 'Ночь', {}),
        ('distinct-album', T(title='Ночь', artists=('Маяк',), album='Берег', source_uri=url),
         text, linked),
        ('missing-artist', T(title='Ночь', album='Берег', source_uri=url), 'Ночь',
         {'Текст со ссылкой': 'Ночь\n'+url, 'Копировать ссылку': url}),
        ('edited-card', T(title='Исходное', artists=('Другой',), album='Исходный альбом',
                          source_uri=url), text, linked),
    )

    def tap(code):
        x.tap(code)
        settle(60)

    def chord(modifier, code):
        x.key(modifier)
        tap(code)
        x.key(modifier, False)
        settle(60)

    def focused_text():
        focus = window.get_focus()
        return [w.get_text() for w in walk(focus) if isinstance(w, Gtk.Label)] if focus else []

    popup = window.text.get_popover()

    def open_menu(labels, button=window.text):
        popup = button.get_popover()
        button.get_last_child().grab_focus()
        tap(36)  # Enter on the native dropdown button.
        try:
            until(lambda: popup.get_visible() and labels[0] in focused_text())
        except AssertionError:
            print('Menu focus timeout', window.shown.track.source_name, window.is_active(),
                  popup.get_visible(), window.get_focus(), focused_text(), window.locks, flush=True)
            raise
        actual = [w.get_text() for w in walk(popup) if isinstance(w, Gtk.Label) and w.get_mapped()]
        assert actual == labels, (actual, labels)

    try:
        subprocess.run(['setxkbmap', '-layout', 'us'], env=x.env, check=True)
        window.maximize()
        until(lambda: window.is_maximized() and window.get_width() == x.size[0])
        for source, track, expected, copies in cases:
            window._clear_selection()
            window.menu.grab_focus()
            controller.update('one', source, P.PLAYING, replace(track, duration_us=205000000))
            until(lambda: window.visible_card() == controller.card)
            if source == 'edited-card':
                original = window.shown.track
                controller.edit(window.shown, 'МАЯК — Ночь', 'Маяк', 'Берег')
                until(lambda: window.visible_card() == controller.card)
                assert window.shown.edited and window.shown.original == original
            shown = window.shown
            has_album = source in ('local-player', 'distinct-album', 'missing-artist', 'edited-card')
            assert window.spread.labels[2].get_text() == ('Берег' if has_album else '3:25')
            window.get_clipboard().set_content(Gdk.ContentProvider.new_for_value('pending'))
            x.click(*point(window, window.text.get_child().get_parent()))
            until(lambda: read_clipboard(window) == expected)
            assert read_clipboard(window) == expected
            navigation = (['Открыть источник'] if track.http_source_uri else []) + ['Найти в браузере']
            labels = [*copies, *navigation]
            assert window.formats.get_n_items() == (2 if copies else 1)
            for i, section_labels in enumerate(([list(copies)] if copies else []) + [navigation]):
                section = window.formats.get_item_link(i, 'section')
                assert [section.get_item_attribute_value(j, 'label', None).unpack()
                        for j in range(section.get_n_items())] == section_labels
            if copies:
                section = window.formats.get_item_link(0, 'section')
                assert [section.get_item_attribute_value(j, 'target', None).unpack()
                        for j in range(section.get_n_items())] == ['text_with_link', 'copy_link']
            for index, label in enumerate(labels):
                window.get_clipboard().set_content(Gdk.ContentProvider.new_for_value('pending'))
                open_menu(labels)
                assert popup in window.locks and window.shown is shown
                separators = [w for w in walk(popup) if isinstance(w, Gtk.Separator) and w.get_mapped()]
                assert len(separators) == bool(copies), (source, separators)
                if index:
                    tap(116)  # Down, Up, Down must cross the section separator.
                    tap(111)
                    assert labels[0] in focused_text()
                for _ in range(index):
                    tap(116)
                assert label in focused_text(), (label, focused_text())
                if label in copies:
                    # Updates while the menu is open must keep its captured formats.
                    controller.update('one', 'next', P.PLAYING, T(title='Следующий'))
                    settle(100)
                    assert window.shown is shown, (
                        source, index, popup.get_visible(), tuple(window.locks),
                        shown.track, window.shown.track)
                    tap(36)
                    until(lambda: not popup.get_visible())
                    assert read_clipboard(window) == copies[label], (source, label)
                    controller.update('one', source, P.PLAYING, shown.track)
                    # On A → B → A the compositor may still present the first A
                    # while GTK has already prepared B. Capture only the new A.
                    until(lambda: window.shown is controller.card and window.visible_card() == controller.card)
                    shown = window.shown
                else:
                    with patch.object(dialogs, 'open_uri') as opened:
                        tap(36)
                        until(lambda: opened.called)
                        target = url if label == 'Открыть источник' else (
                            'https://www.google.com/search?q=' +
                            ('%D0%9D%D0%BE%D1%87%D1%8C' if not shown.track.artists else
                             '%D0%9C%D0%B0%D1%8F%D0%BA+%D0%9D%D0%BE%D1%87%D1%8C'))
                        opened.assert_called_once_with(window, target)
            if shown.held:
                controller.toggle_hold(shown)
                until(lambda: window.visible_card() == controller.card)
            print('Native text sharing:', source, repr(expected), copies, flush=True)

        # All three fields remain independently accessible without the removed actions.
        controller.update('one', 'selection', P.PLAYING, T(title='Ночь', artists=('Маяк',), album='Берег'))
        until(lambda: window.visible_card() == controller.card)
        for label in window.spread.labels:
            for method in ('mouse', 'keyboard'):
                window._clear_selection()
                window.menu.grab_focus()
                if method == 'mouse':
                    x.click(*point(window, label))
                    settle(25)
                    x.click(*point(window, label))
                else:
                    for _ in range(20):
                        tap(23)  # Native Tab reaches the selectable label.
                        if window.get_focus() is label:
                            break
                    assert window.get_focus() is label
                    tap(110)  # Home, Shift+End.
                    chord(50, 115)
                until(lambda: label.get_selection_bounds() == (True, 0, len(label.get_text())))
                chord(37, 54)  # Ctrl+C.
                assert read_clipboard(window) == label.get_text(), method
                tap(9)
                assert not label.get_selection_bounds()[0]
        print('Native text sharing: PASS (clipboard, sections, keyboard, mouse, captured menu)', flush=True)

        popup = window.image.get_popover()
        labels = ['Сохранить карточку']
        open_menu(labels, window.image)
        assert not any(isinstance(w, Gtk.Separator) and w.get_mapped() for w in walk(popup))
        tap(9)
        source = Path(GLib.get_user_cache_dir()) / 'native-art.png'
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(pixels(17, 29).save_to_bufferv('png', [], [])[1])
        controller.update('one', 'local', P.PLAYING, T(title='Кадр', artwork_uri=source.as_uri()))
        until(lambda: controller.card.artwork and window.visible_card() == controller.card)
        source.unlink()
        captured = window.shown
        expected = Gdk.Texture.new_for_pixbuf(captured.artwork.pixbuf).save_to_png_bytes().get_data()
        labels += ['Копировать обложку', 'Сохранить обложку']
        open_menu(labels, window.image)
        assert sum(isinstance(w, Gtk.Separator) and w.get_mapped() for w in walk(popup)) == 1
        tap(116)
        tap(116)
        assert labels[2] in focused_text()
        tap(111)
        assert labels[1] in focused_text()
        controller.update('one', 'next', P.PLAYING, T(title='Следующий'))
        settle()
        assert window.shown == captured
        tap(36)
        until(lambda: not window.outputs.pending and window.visible_card() == controller.card)
        assert read_png(window) == expected
        assert window.files.get_n_items() == 1
        # Identical pixels can have different action targets. Replace the
        # selected endpoint after the menu opens, then use the actual keys.
        one = T(title='Ночь', artists=('Маяк',), album='Берег', track_id='/same',
                source_uri=url, duration_us=60000000)
        two = replace(one, artists=('Маяк', 'МАЯК'), source_uri=url+'2', duration_us=90000000)
        with patch('propan_track.application.choice', return_value=(.60, .52)):
            controller.update('one', 'Same', P.PLAYING, one)
            until(lambda: window.visible_card() == controller.card)
            controller.update('second', 'Same', P.PLAYING, two)
            until(lambda: window.visible_card() == controller.card)
            assert window.visible_card().track.source_id == 'second'
            open_menu([*linked, 'Открыть источник', 'Найти в браузере'])
            tap(116)
            controller.remove('second')
            controller.update('second', 'Same', P.PLAYING, one)
            settle(140)
            tap(36)
            until(lambda: read_clipboard(window) == two.source_uri)
            until(lambda: not window.locks and window.shown == controller.card)
            # The old row must not select a new owner of the same name.
            window.sources.grab_focus()
            tap(36)
            until(lambda: window.sources.get_popover().get_visible())
            until(lambda: 'Автоматически' in focused_text())
            tap(116)
            tap(116)
            assert any('Same' in text for text in focused_text())
            controller.remove('second')
            controller.update('second', 'Same', P.PLAYING, two)
            settle(120)
            tap(36)
            until(lambda: not window.sources.get_popover().get_visible())
            assert controller.state.manual_source_id is None
            assert window.toast and window.toast.get_title() == 'Источник закрыт. Выберите другой источник.'
            window.toast.dismiss()
            controller.remove('second')
            until(lambda: window.visible_card() == controller.card and not window.locks)
        print('Native source replacement and invisible link refinement: PASS', flush=True)
        print('Native artwork sharing: PASS (sections, keyboard, captured PNG)', flush=True)
    finally:
        window.image.get_popover().popdown()
        window.text.get_popover().popdown()
        window._clear_selection()
        window.menu.grab_focus()
        settings.props.gtk_xft_dpi = prior_dpi
        controller.changed = prior_changed
        window.unmaximize()
        until(lambda: not window.is_maximized())
        del window._native_test
        x.close()


def check_playback_comparison(window, controller, folder=None):
    """Actual composited state comparison, including all static fallback modes."""
    x = XTest()
    settings = window.get_settings()
    prior = settings.props.gtk_xft_dpi, settings.props.gtk_enable_animations, controller.changed
    controller.changed = window._session_changed
    settings.props.gtk_enable_animations = False
    results = []
    try:
        if folder:
            folder = Path(folder)
            folder.mkdir(parents=True, exist_ok=True)
        window.maximize()
        until(lambda: window.is_maximized())
        for label, state, dpi, narrow in (('playing-reduced', P.PLAYING, 122880, False),
                                           ('paused-reduced', P.PAUSED, 122880, False),
                                           ('playing-hidden-art', P.PLAYING, 196608, True)):
            settings.props.gtk_xft_dpi = dpi
            if narrow:
                window.unmaximize()
                until(lambda: not window.is_maximized())
                window.set_default_size(440, 400)
            window.menu.grab_focus()
            controller.update('one', 'Длинное имя источника ' * 20, state,
                              T(title='Последний поезд до моря', artists=('Маяк',), album='Берег'))
            until(lambda: window.shown.status == state and window.shown.track.title == 'Последний поезд до моря')
            settle(220)
            status = window.static_status if window.static_context.get_mapped() else window.source_status
            text = 'Играет ·' if state == P.PLAYING else 'Пауза ·'
            assert status.get_mapped() and status.get_text() == text
            assert not status.get_layout().is_ellipsized()
            if narrow:
                assert not window.spread.art_bounds
            results.append((label, (window.get_width(), window.get_height()), status.get_text(),
                            window.spread.style.get_high_contrast(), bool(window.spread.art_bounds)))
            if folder:
                x.screenshot(folder/(label+'.png'))
        if folder:
            (folder/'playback.json').write_text(json.dumps(results, ensure_ascii=False, indent=2)+'\n')
    finally:
        settings.props.gtk_xft_dpi, settings.props.gtk_enable_animations = prior[:2]
        controller.changed = prior[2]
        window.unmaximize()
        settle(100)
        x.close()
    print('Visible playback comparison', results, flush=True)


def check_capture(window, controller, folder=None, *, atomic=True):
    """Copy, edit and text selection at 0/20/60/100 ms, with painted identity.

    Baseline mode observes the original crossfade without asserting a fix.
    Native delivery latency is recorded separately from the requested offset.
    The optional Xvfb recording is an actual composited display capture.
    """
    x = XTest()
    window._native_test = x
    prior_changed = controller.changed
    controller.changed = window._session_changed
    settings = window.get_settings()
    settings.props.gtk_enable_animations = True
    settings.props.gtk_xft_dpi = 96*1024
    window.maximize()
    until(lambda: window.is_maximized() and window.get_width() == x.size[0])
    surface = window.get_content()
    begin = monotonic()
    frames, presses, records, edited, copied, images, screen_frames = [], [], [], [], [], [], []
    region = None

    def painted(_):
        frames.append({'ms': round((monotonic()-begin)*1000, 3), 'card': identity(window.shown),
                       'old_surface': bool(getattr(surface, 'transitioning', False)),
                       'blend': surface._fade.get_value() if hasattr(surface, '_fade') else 1})

    def pressed(*_):
        visible = window.visible_card() if hasattr(window, 'visible_card') else window.shown
        press = {'ms': round((monotonic()-begin)*1000, 3), 'card': identity(visible),
                 'widget_card': identity(window.shown),
                 'last_frame': frames[-1].copy() if frames else None}
        if hasattr(window, 'presented'):
            press['last_frame'] = {'card': identity(visible), 'old_surface': False,
                                   'native_frame': window.presented.frame, 'presented_us': window.presented.time}
        counter = clock.get_frame_counter()
        press['timings'] = [(i, t.get_frame_time(), t.get_complete(), t.get_presentation_time(),
                             t.get_predicted_presentation_time()) for i in range(max(0, counter-3), counter+1)
                            if (t := clock.get_timings(i))]
        if folder and region:
            press['screen'] = f'press-{len(screen_frames):02d}.png'
            screen_frames.append(x.frame(region))
        presses.append(press)

    clock = window.get_frame_clock()
    handler = clock.connect('after-paint', painted)
    observe = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
    observe.connect('pressed', pressed)
    window.add_controller(observe)
    edit = dialogs.edit

    def opening(parent, card):
        edited.append(card)
        edit(parent, card)

    copy = window.copy

    def copying(value):
        copied.append(identity(window.shown))
        copy(value)

    output = window.output

    def outputting(card, save):
        images.append(card.capture())
        output(card, save)

    recorder = None
    if folder:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        recorder = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'x11grab', '-framerate', '60',
                                     '-video_size', '%dx%d' % x.size, '-i', x.env['DISPLAY'],
                                     '-c:v', 'ffv1', str(folder/'capture.mkv')], env=x.env)
    try:
        with patch.object(dialogs, 'edit', opening), patch.object(window, 'copy', copying), \
                patch.object(window, 'output', outputting):
            for action in ('copy', 'png', 'edit', 'selection', 'layout-copy', 'layout-selection'):
                for offset in (0, 20, 60, 100):
                    window.menu.grab_focus()
                    window._clear_selection()
                    a = T(title='ААААА' + (' длинная строка' * 30 if action.startswith('layout-') else ''),
                          artists=('Первый',))
                    b = T(title='БББББ', artists=('Второй',))
                    controller.update('one', 'Источник А', P.PLAYING, a)
                    until(lambda: window.shown.track.title == a.title)
                    settle(250)
                    target = (window.text.get_child().get_parent() if action.endswith('copy') else
                              window.image.get_child().get_parent() if action == 'png' else window.menu
                              if action == 'edit' else window.spread.labels[1])
                    x.point(*(title_point(window) if action.endswith('selection') else point(window, target)))
                    settle(40)
                    tx, ty = title_point(window)
                    region = max(0, round(tx)-130), max(0, round(ty)-65), 260, 130
                    window.get_clipboard().set_content(Gdk.ContentProvider.new_for_value('pending'))
                    start = monotonic()
                    controller.update('one', 'Источник Б', P.PLAYING, b)
                    if offset:
                        settle(offset)
                    if action.startswith('layout-') and offset:
                        until(lambda: window.visible_card().track.title == b.title)
                        x.point(*(title_point(window) if action.endswith('selection') else point(window, target)))
                        settle(12)
                    injection = monotonic()
                    first_press = len(presses)
                    x.button()
                    x.button(False)
                    until(lambda: len(presses) > first_press)
                    press = presses[first_press]
                    if action.endswith('copy'):
                        until(lambda: read_clipboard(window) in (a.combined_display, b.combined_display))
                        value = read_clipboard(window)
                        captured = copied[-1]
                    elif action == 'png':
                        until(lambda: window.get_clipboard().get_formats().contain_mime_type('image/png'))
                        png = read_png(window)
                        from propan_track.ui.render import compose
                        expected = compose(*window.outputs.encoder.key_for(images[-1]))[0].save_to_png_bytes().get_data()
                        assert png == expected
                        captured = identity(images[-1])
                        value = 'PNG:' + sha256(png).hexdigest()
                    elif action == 'edit':
                        until(lambda: window.menu.get_popover().get_visible())
                        command = next(w for w in walk(window.menu.get_popover())
                                       if isinstance(w, Gtk.Label) and w.get_text() == 'Исправить сведения…')
                        until(lambda: command.get_mapped() and command.get_width() > 0)
                        settle(40)
                        x.click(*point(window, command))
                        until(lambda: window.get_visible_dialog() is not None)
                        captured = identity(edited[-1])
                        value = edited[-1].track.combined_display
                        settle(220)
                        x.tap(9)  # Escape closes the actual editor.
                        until(lambda: window.get_visible_dialog() is None)
                    else:
                        # A second native click selects a whole word. Ctrl+C is
                        # delivered to GtkLabel, including its native selection.
                        settle(25)
                        x.button()
                        x.button(False)
                        label = window.spread.labels[1]
                        until(lambda: label.get_selection_bounds()[0])
                        x.key(37)
                        x.tap(54)
                        x.key(37, False)
                        until(lambda: read_clipboard(window) != 'pending')
                        value = read_clipboard(window)
                        captured = identity(window.shown)
                        press = presses[-1]
                    record = {'action': action, 'requested_ms': offset,
                              'injected_ms': round((injection-start)*1000, 3),
                              'first_press': presses[first_press], 'press': press,
                              'captured': captured, 'value': value}
                    records.append(record)
                    if atomic:
                        # A selection gesture (including its second click) owns
                        # the snapshot captured on its first native press. An
                        # already submitted compositor frame can finish later;
                        # it must not retarget that in-progress gesture.
                        anchor = presses[first_press]
                        assert anchor['last_frame'] and not anchor['last_frame']['old_surface'], record
                        assert anchor['last_frame']['native_frame'] is not None, record
                        assert anchor['last_frame']['presented_us'] > 0, record
                        assert window.presentation_feedback, 'HELD native presentation timestamps unavailable'
                        assert anchor['card'] == anchor['last_frame']['card'] == captured, record
                        if action != 'png':
                            assert value in captured[1] if action.endswith('selection') else captured[1] in value, record
                    window._clear_selection()
                    settle(100)
                    until(lambda: window.shown == controller.card and window.visible_card() == controller.card)
        if folder:
            (folder/'capture.json').write_text(json.dumps(records, ensure_ascii=False, indent=2)+'\n')
            for index, frame in enumerate(screen_frames):
                x.save_frame(frame, folder/f'press-{index:02d}.png')
            x.screenshot(folder/'after.png')
        print('Native capture', json.dumps(records, ensure_ascii=False), flush=True)
    finally:
        if folder:
            (folder/'capture.json').write_text(json.dumps(records, ensure_ascii=False, indent=2)+'\n')
            for index, frame in enumerate(screen_frames):
                x.save_frame(frame, folder/f'press-{index:02d}.png')
        if recorder:
            recorder.terminate()
            recorder.wait(10)
        clock.disconnect(handler)
        window.remove_controller(observe)
        window.unmaximize()
        until(lambda: not window.is_maximized())
        del window._native_test
        controller.changed = prior_changed
        x.close()
    print('Native capture: PASS' if atomic else 'Native capture: baseline observation', flush=True)


def check_shortcut_input(window, folder=None):
    """Native inhibition, physical RU/US keys, release, focus and Apply guards.

    GSettings is real on the memory backend. The launcher lookup alone is a
    fixture: no installed launcher is changed and no global shortcut is run.
    """
    from propan_track.rules.shortcut import DraftKind, Reason, ShortcutError
    from propan_track.services import shortcut as s
    from propan_track.ui.shortcut import ShortcutPage
    assert os.environ.get('GSETTINGS_BACKEND') == 'memory'
    x = XTest()
    window._native_test = x
    results = []

    def tap(code, delay=80):
        x.tap(code)
        settle(delay)

    def chord(*codes):
        for code in codes:
            x.key(code)
            settle(15)
        for code in reversed(codes):
            x.key(code, False)
            settle(15)

    def grant(page):
        settle(200)
        if not page.session.granted:
            # GNOME Shell's disposable permission prompt defaults to Allow.
            tap(36, 180)
        until(lambda: page.session.granted and page.field.has_focus(), timeout=4)
        assert page.session.surface.get_property('shortcuts-inhibited')

    def open_page():
        window.activate_action('win.shortcut', None)
        until(lambda: window.secondary_window is not None)
        dialog = window.secondary_window
        page = next(w for w in walk(dialog) if isinstance(w, ShortcutPage))
        until(lambda: page.session is not None)
        grant(page)
        dialog._native_test = x
        dialog.maximize()
        until(lambda: dialog.is_maximized())
        settle(100)
        return dialog, page

    try:
        # A single US group makes the first physical-key expectations explicit.
        subprocess.run(['setxkbmap', '-layout', 'us'], env=x.env, check=True)
        with patch.object(s, '_launcher', return_value=Path('/usr/bin/propan-track')):
            adapter = s.Shortcut()
            adapter.change(adapter.read(), '<Control><Alt>m')
            for commit in (False, True):
                dialog, page = open_page()
                tap(38)  # plain A
                assert page.edit.draft.kind == DraftKind.INVALID and page.disable.get_sensitive()
                assert not page.apply.get_sensitive() and adapter.read().binding == '<Control><Alt>m'
                if commit:
                    tap(22)  # Backspace stages disable.
                else:
                    # Tab from the field reaches the visible Disable action.
                    tap(23)
                    assert dialog.get_focus() is page.disable
                    tap(36)
                assert page.edit.draft.kind == DraftKind.DISABLE and page.ready
                assert adapter.read().binding == '<Control><Alt>m'
                if commit:
                    # Field -> Cancel -> Apply (Disable is now insensitive).
                    tap(23)
                    assert dialog.get_focus() is page.cancel
                    x.key(50)
                    tap(23)
                    x.key(50, False)
                    until(lambda: dialog.get_focus() is page.field)
                    tap(23)
                    tap(23)
                    assert dialog.get_focus() is page.apply
                    tap(36)
                else:
                    tap(9)
                until(lambda: window.secondary_window is None)
                assert bool(adapter.read().binding) == (not commit)
                results.append(('invalid-disable-' + ('apply' if commit else 'cancel'), 'PASS'))

            dialog, page = open_page()
            # Physical modifiers remain held while attempting to Apply by mouse.
            for code in (37, 64, 58):
                x.key(code)
                settle(30)
            assert page.candidate == '<Control><Alt>m' and not page.ready
            # Actual input cannot activate the insensitive Apply.
            x.click(*point(dialog, page.apply))
            settle(60)
            assert not adapter.read().binding and dialog.get_mapped()
            for code in (58, 64, 37):
                x.key(code, False)
                settle(25)
            until(lambda: page.ready)
            results.append(('US-held-modifiers-release', 'PASS'))

            # A failed successful-snapshot read must recover without reopening.
            candidate = page.candidate
            with patch.object(page.adapter, 'read', side_effect=ShortcutError(Reason.INCOMPLETE)):
                page._changed()
                until(lambda: page.edit.unknown is not None)
                assert not page.ready and not page.stale and page.candidate == candidate
            x.click(*point(dialog, page.field))
            until(lambda: page.ready)
            assert page.candidate == candidate
            results.append(('read-failure-recovery', 'PASS; injected read failure'))

            # Russian-only active group plus an explicit US alternate: physical J
            # must capture Latin j and display О. Check the delivered GDK keymap.
            subprocess.run(['setxkbmap', '-layout', 'ru,us'], env=x.env, check=True)
            settle(180)
            grant(page)
            chord(37, 64, 44)
            assert page.candidate == '<Control><Alt>j' and page.ready, (page.candidate, page.reason.get_text())
            assert 'О' in page.display_text, page.display_text
            chord(37, 50, 12)  # Ctrl+Shift+3 maps the digit, not the shifted symbol.
            assert page.candidate == '<Shift><Control>3' and page.ready, (page.candidate, page.reason.get_text())
            results.append(('RU-US-physical-position-shift-digit', 'PASS'))
            tap(66)  # Caps Lock
            chord(37, 64, 44)
            tap(66)
            assert page.candidate == '<Control><Alt>j' and page.ready

            # Leave/re-enter via real Tab and Shift+Tab, then compositor revoke.
            tap(23)
            assert not page.field.has_focus() and not page.session.granted
            x.key(50)
            tap(23)
            x.key(50, False)
            grant(page)
            chord(133, 9)  # Super+Escape is handled by Mutter, revoking the grant.
            until(lambda: not page.session.granted)
            assert dialog.get_mapped()
            # An explicit field click must retry without automatic request loops.
            dialog.maximize()
            until(lambda: dialog.is_maximized())
            settle(100)
            x.click(*point(dialog, page.field))
            grant(page)
            results.append(('Tab-ShiftTab-revocation-explicit-retry', 'PASS'))

            # A genuinely different saved record rejects this preserved draft.
            adapter.change(adapter.read(), '<Control><Alt>k')
            until(lambda: page.stale)
            assert not page.ready and page.candidate == '<Control><Alt>j'
            tap(9)
            until(lambda: window.secondary_window is None)
            assert adapter.read().binding == '<Control><Alt>k'
            adapter.change(adapter.read(), '')
            results.append(('external-change-Escape-preserves-record', 'PASS'))
    finally:
        subprocess.run(['setxkbmap', '-layout', 'us'], env=x.env, check=True)
        for code in (9, 12, 22, 23, 36, 37, 38, 44, 50, 58, 64, 133):
            x.key(code, False)
        if window.secondary_window:
            window.secondary_window.close()
            settle(100)
        del window._native_test
        x.close()
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        (Path(folder)/'shortcut-input.json').write_text(json.dumps(results, ensure_ascii=False, indent=2)+'\n')
    print('Native shortcut input', results, flush=True)
    print('Native shortcut input: PASS', flush=True)
