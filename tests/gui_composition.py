"""Independent composition oracle: measured logical bounds, not header_shift."""

from dataclasses import replace

from gi.repository import Gio, Gtk

from propan_track.core.models import PlaybackState as P, TrackSnapshot as T
from propan_track.ui.render import cover_frame
from tests.native import pixels, settle, until


def bounds(widget, parent):
    ok, value = widget.compute_bounds(parent)
    assert ok
    return value


def measure(window):
    """Pango logical lines and visible cover outline, excluding light/shadows.

    cover_frame describes what is drawn, not the expected center. The oracle
    below uses the independently specified window/header relation.
    """
    edges = []
    for label in window.spread.labels:
        if label.get_mapped():
            box = bounds(label, window)
            logical = label.get_layout().get_pixel_extents()[1]
            x, y = label.get_layout_offsets()
            edges.append((box.get_x()+x+logical.x, box.get_y()+y+logical.y,
                          box.get_x()+x+logical.x+logical.width,
                          box.get_y()+y+logical.y+logical.height))
    if window.spread.art_bounds:
        box = cover_frame(window.shown.artwork, *window.spread.art_bounds,
                          portrait=window.spread.portrait).bounds
        origin = bounds(window.spread, window)
        edges.append((origin.get_x()+box.get_x(), origin.get_y()+box.get_y(),
                      origin.get_x()+box.get_x()+box.get_width(),
                      origin.get_y()+box.get_y()+box.get_height()))
    pair = min(e[0] for e in edges), max(e[2] for e in edges)
    for button in window.actions.buttons:
        box = bounds(button, window)
        edges.append((box.get_x(), box.get_y(), box.get_x()+box.get_width(), box.get_y()+box.get_height()))
    return pair, (min(e[0] for e in edges), min(e[1] for e in edges),
                  max(e[2] for e in edges), max(e[3] for e in edges))


def expected_center(height, header):
    # Contract knots: at H=400 the center is H/2+3*header/8;
    # at H=600 it is H/2+3*header/16; from H=800 it is H/2.
    # Linear interpolation between the fixed knots is intentional policy.
    fraction = .375 if height <= 400 else 0 if height >= 800 else .375*(800-height)/400
    return height/2 + header*fraction


def check_composition_contract(window, controller, art):
    settings = window.get_settings()
    original_dpi = settings.props.gtk_xft_dpi
    results = []
    sizes = ((440, 400), (660, 400), (1000, 600), (440, 800), (440, 1014),
             (440, 559), (440, 560), (440, 561), (660, 800), (660, 400))
    try:
        for scale in (1, 1.25, 1.5, 2):
            settings.props.gtk_xft_dpi = round(96*1024*scale)
            for index, (width, height) in enumerate(sizes):
                # Risk selection: short/long, wide/portrait/missing art at
                # minimum, portrait and row thresholds, rather than a product.
                title = 'Рассвет' if index % 3 else 'Последний поезд через далёкий берег моря'
                shape = ((160, 90), (60, 100), None)[index % 3]
                if shape:
                    pixels(*shape, 0x00EE00FF).savev(str(art), 'png', [], [])
                track = T(title=title, artists=('Маяк',), album='Берег', duration_us=205000000,
                          artwork_uri=art.as_uri() if shape else None)
                controller.update('one', 'Очень длинное имя источника ' * 20, P.PLAYING, track)
                until(lambda: not window.shown.artwork_pending)
                window.menu.grab_focus()
                window.set_size_request(440, 400)
                window.set_default_size(width, height)
                print('Composition request', scale, width, height, flush=True)
                settle(180)
                allocation = window.get_width(), window.get_height()
                settle(50)
                assert allocation == (window.get_width(), window.get_height()), (scale, allocation)
                # A transient height-for-width minimum may make GTK retain a
                # slightly wider native allocation. Qualify and report that
                # real surface instead of claiming that the request was met.
                assert allocation[0] >= width and allocation[1] >= height
                pair, group = measure(window)
                actual = window.get_width(), window.get_height()
                header = window.get_content().get_first_child().get_height()
                scrolling = window.spread.get_height() > window.scroll.get_height()+1
                # The existing policy clamps the viewport at the header before
                # sacrificing its native top padding. Visible glyphs can still
                # start 24 px below it; that is not freely centerable space.
                constrained = bounds(window.scroll, window).get_y() <= header+1
                error = (group[1]+group[3])/2 - expected_center(actual[1], header)
                assert abs(sum(pair)-actual[0]) <= 2, (actual, pair)
                assert abs(group[0]+group[2]-actual[0]) <= 2, (actual, group)
                assert all(b.get_mapped() and b.get_sensitive() for b in window.actions.buttons)
                assert group[3] <= actual[1]-24+1, (actual, group)
                if not scrolling and not constrained:
                    assert abs(error) <= 3, (scale, actual, group, header, error)
                if scrolling:
                    adj = window.scroll.get_vadjustment()
                    assert adj.get_upper() > adj.get_page_size()
                status = window.static_status if window.static_context.get_mapped() else window.source_status
                assert status.get_mapped() and status.get_text() == 'Играет ·'
                assert not status.get_layout().is_ellipsized()
                sw, sh = status.get_layout().get_pixel_size()
                assert sw <= status.get_width()+1 and sh <= status.get_height()+1
                status_box = bounds(status, window)
                assert status_box.get_x() >= 0 and status_box.get_x()+status_box.get_width() <= actual[0]
                if width == 440 and height == 400:
                    window.feedback('Карточка сохранена', saved_file=Gio.File.new_for_path(str(art)))
                    assert status.get_mapped(), (scale, 'save feedback hid Playing')
                    window._hide_saved()
                results.append((scale, (width, height), actual, round(error, 3), scrolling, constrained,
                                bool(window.spread.art_bounds), window.actions.stacked))
        # Window states use their real allocation on this disposable output.
        for mode in ('maximize', 'fullscreen'):
            getattr(window, mode)()
            until(lambda: window.is_fullscreen() if mode == 'fullscreen' else window.is_maximized())
            settle(150)
            pair, group = measure(window)
            assert abs((group[1]+group[3])/2-window.get_height()/2) <= 3
            assert abs(sum(pair)-window.get_width()) <= 2
            print('Composition expanded', mode, window.get_width(), window.get_height(), group, flush=True)
        window.unfullscreen()
        window.unmaximize()
        until(lambda: not window.is_fullscreen() and not window.is_maximized())
    finally:
        settings.props.gtk_xft_dpi = original_dpi
        window.set_default_size(660, 400)
        settle()
    for result in results:
        print('Composition contract', result, flush=True)
    print('Composition independent oracle: PASS; logical bounds, not optical acceptance', flush=True)
