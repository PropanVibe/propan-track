"""GTK export, Gio writes and native PNG handoff in a disposable profile."""

from dataclasses import replace
from unittest.mock import Mock, patch

from propan_track.core.cards import Card, DISC_TONES
from propan_track.core.models import PlaybackState, TrackSnapshot
from propan_track.services.artwork import validate_image_bytes
from propan_track.ui import render
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, PangoCairo
from tests.native import jpeg, pixels, settle, until


def pixel_reader(png):
    image = GdkPixbuf.Pixbuf.new_from_stream(Gio.MemoryInputStream.new_from_bytes(png))
    assert (image.get_width(), image.get_height()) == (1920, 1080)
    assert image.get_has_alpha()
    data, stride = image.get_pixels(), image.get_rowstride()

    def read(x, y):
        i = y*stride + x*4
        return data[i:i+4]

    assert all(read(x, y)[3] == 0 for x in (0, 1919) for y in (0, 1079))
    assert read(960, 540)[3] == 255
    # The shadow fades to transparent before reaching the canvas edge.
    assert read(960, 1079)[3] == 0 < read(960, 1063)[3] < read(960, 1054)[3] < 64
    assert read(960, 1054)[3] > read(960, 25)[3]
    return read


def luminance(rgb):
    def linear(v):
        return v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4
    return sum(weight*linear(v) for weight, v in zip((.2126, .7152, .0722), rgb))


def contrast(card, font):
    # Render the actual backplate without glyphs and sample each text region.
    _, x, rows, total, _ = render.arrange(card.track, card.artwork, font)
    with patch.object(Gtk.Snapshot, "append_layout"):
        read = pixel_reader(render.compose.__wrapped__(*card.image_key, font)[0].save_to_png_bytes())
    assert len(rows) == 3
    for layout, top, fg in rows:
        left = round(x*render.PNG_SCALE)
        y = round(((900-total)/2 + top)*render.PNG_SCALE)
        width, height = (round(v*render.PNG_SCALE) for v in layout.get_pixel_size())
        assert left+width <= 1776 and 0 <= y <= 1080-height
        brightest = max(luminance(v/255 for v in read(i, j))
                        for i in range(left, left+width, 12) for j in range(y, y+height, 12))
        assert (luminance((fg.red, fg.green, fg.blue))+.05)/(brightest+.05) >= 4.5


def check_font(window, card):
    settings = window.get_settings()
    original = settings.props.gtk_font_name
    context = PangoCairo.FontMap.get_default().create_context()
    a, b = (context.load_font(Pango.FontDescription.from_string(alias)).describe().get_family()
            for alias in ("Sans 11", "Serif 11"))
    assert a != b, "Need two installed font families"
    jobs = window.outputs
    copies, saves = [], []
    try:
        settings.props.gtk_font_name = a + " 11"
        jobs.request(card, False, copies.append)
        until(lambda: copies)
        jobs.request(card, False, copies.append)
        assert len(copies) == 2 and copies[0] is copies[1]
        refined = replace(card, track=replace(card.track, source_uri="https://example.org/new",
                                              duration_us=30000000, track_id="/new"))
        assert card.image_key != refined.image_key
        same_pixels = []
        jobs.request(refined, False, same_pixels.append)
        assert same_pixels and same_pixels[0] is copies[0]
        assert render.compose.__wrapped__(*refined.image_key, a + " 11")[0].save_to_png_bytes().equal(copies[0].png)
        settings.props.gtk_font_name = b + " 11"
        jobs.request(card, False, copies.append)
        until(lambda: len(copies) == 3)
        fresh = render.compose.__wrapped__(*card.image_key, b + " 11")[0].save_to_png_bytes()
        assert not fresh.equal(copies[0].png) and fresh.equal(copies[2].png)

        # Change the font before the first paint and supersede only the copy.
        settings.props.gtk_font_name = a + " 11"
        jobs.request(card, True, saves.append)
        jobs.request(card, False, copies.append)
        settings.props.gtk_font_name = b + " 11"
        jobs.request(card, False, copies.append)
        settings.props.gtk_font_name = b + " Italic 11"
        until(lambda: not jobs.pending)
        assert len(saves) == 1 and saves[0].png.equal(copies[0].png)
        assert len(copies) == 4 and copies[-1].png.equal(fresh)
    finally:
        settings.props.gtk_font_name = original


def check_composition(track, art, font):
    bounds, left, rows, height, _ = render.arrange(track, art, font)
    frame = render.cover_frame(art, *bounds).bounds
    right = left + max(layout.get_pixel_size()[0] for layout, _, _ in rows)
    # A centered 85% column, measured from the visible cover or disc.
    assert frame.get_x() >= 120 and right <= 1480 and height <= 852
    assert abs(frame.get_x() - (1600-right)) <= 1
    assert abs(left - frame.get_x() - frame.get_width() - 68) <= 1
    assert all(layout.get_width() == round(1360-frame.get_width()-68)*Pango.SCALE
               for layout, _, _ in rows)


def check_lighting(card, font):
    scene = Gtk.Snapshot()
    render.wash(scene, 660, 400, card.tone, render.rect(200, 120, 160, 160), True, roomy=False)
    texture = render._render_texture(scene, render.rect(0, 0, 660, 400))
    stream = Gio.MemoryInputStream.new_from_bytes(texture.save_to_png_bytes())
    pixels = GdkPixbuf.Pixbuf.new_from_stream(stream)
    row = 200 * pixels.get_rowstride()
    alpha = pixels.get_pixels()[row+3:row+660*4:4]
    assert 135 > alpha[280] > alpha[360] > alpha[420] > alpha[480]
    for snapshot in (card, replace(card, artwork=None)):
        key = (*snapshot.image_key, font)
        expected = render.compose(*key)[0].save_to_png_bytes()
        assert render.compose.__wrapped__(*key)[0].save_to_png_bytes().equal(expected)


def check_export(window):
    track = TrackSnapshot(title="Ветер", artists=("Маяк",), album="Берег")
    check_font(window, Card(track))
    font = window.get_settings().props.gtk_font_name
    bounds = render.arrange(track, None, font)[0]
    disc = render.cover_frame(None, *bounds).bounds
    # Sample just above the disc in the actual export, away from text and shadow.
    x = round(disc.get_center().x * render.PNG_SCALE)
    y = round((disc.get_y() - 50) * render.PNG_SCALE)
    for tone, channel in zip(DISC_TONES, (2, 1, 0)):
        card = Card(track, disc_tone=tone)
        image, _ = render.compose(*window.outputs.encoder.key_for(card))
        rgb = pixel_reader(image.save_to_png_bytes())(x, y)[:3]
        assert rgb[channel] == max(rgb) and max(rgb) - min(rgb) > 15
        contrast(card, font)

    def exported(snapshot):
        return render.compose(*Card(snapshot).image_key, font)[0].save_to_png_bytes()

    assert exported(replace(track, duration_us=205_000_000)).equal(exported(track))
    for duration in (None, 205_000_000):
        plain = replace(track, album=None, duration_us=duration)
        repeated = replace(plain, title="маяк  –  Ветер", artists=("Маяк", "МАЯК"), album="ВЕТЕР")
        assert exported(repeated).equal(exported(plain))
    plain = TrackSnapshot(title="Ветер (Live)", artists=("Маяк", "Café"), duration_us=205_000_000)
    repeated = replace(plain, title="МАЯК,  маяк, Cafe\u0301 – Ветер\t(Live)",
                       artists=("Маяк", "МАЯК", "Café"), album="ВЕТЕР (LIVE)")
    assert exported(repeated).equal(exported(plain))
    square = pixels(40, 40, 0x00EE00FF).save_to_bufferv("png", [], [])[1]
    padded = pixels(640, 360, 0x284239FF)
    padded.new_subpixbuf(80, 0, 480, 360).fill(0x00EE00FF)
    four_three = padded.save_to_bufferv("png", [], [])[1]
    wide = pixels(640, 360, 0x00EE00FF).save_to_bufferv("png", [], [])[1]
    long = TrackSnapshot(title="Путешествие на край света " * 6, artists=("Маяк",),
                         album="Альбом с очень длинным названием", duration_us=207000000)
    square_layout = render.arrange(track, validate_image_bytes(square, "file:///square"), font)[:2]
    for data, width, height in ((None, 0, 0), (square, 734, 734), (four_three, 734, 551),
                                (wide, 734, 413), (jpeg(1), 734, 367),
                                (jpeg(6), 367, 734), (jpeg(8), 367, 734)):
        art = validate_image_bytes(data, "file:///test") if data else None
        check_composition(track, art, font)
        check_composition(long, art, font)
        card = Card(track, artwork=art)
        image, short = render.compose(*card.image_key, font)
        assert not short
        png = image.save_to_png_bytes()
        read = pixel_reader(png)
        # Measure the green cover in the final PNG, including the rotated JPEG.
        if data:
            assert render.arrange(track, art, font)[:2] == square_layout

            def green(pixel):
                return pixel[1] > 180 and pixel[0] < 60

            # The whole composition now centers on the measured text.
            stripe = [x for x in range(1920) if green(read(x, 540))]
            center = stripe[len(stripe)//2]
            actual_height = sum(green(read(center, y)) for y in range(1080))
            assert abs(len(stripe)-width) <= 3 and abs(actual_height-height) <= 3
            assert stripe[0] >= 143 and stripe[-1] < render.arrange(track, art, font)[1]*render.PNG_SCALE
            contrast(card, font)
    details = render.typography(long, 520, font, 746)[0][-1][0]
    assert details.get_text() == long.album
    assert not details.is_ellipsized()
    # Repeat the last portrait from the narrow 200% case at normal window size.
    window.get_settings().props.gtk_xft_dpi = 122880
    window.set_default_size(744, 446)
    until(lambda: window.get_width() == 744)
    assert render.compose.__wrapped__(*card.image_key, font)[0].save_to_png_bytes().equal(png)
    assert render.compose(*Card(TrackSnapshot(title="Поезд " * 140)).image_key, font)[1]


def png_receiver(tmp):
    # Only register in measure-ui's disposable profile.
    assert GLib.get_user_data_dir() == GLib.get_user_config_dir() == str(tmp)
    apps = tmp / "applications"
    apps.mkdir(exist_ok=True)
    receiver = tmp / "receive.py"
    receiver.write_text("""import sys
from pathlib import Path
path = Path(sys.argv[1])
Path(__file__).with_suffix(".out").write_bytes(bytes(path) + b"\\0" + path.read_bytes())
""")
    desktop = apps / "track-test.desktop"
    desktop.write_text("[Desktop Entry]\nType=Application\nName=PNG test\nMimeType=image/png;\n"
                       f'Exec=/usr/bin/python3 -IB "{receiver}" %f\n')
    (tmp / "mimeapps.list").write_text(f"[Default Applications]\nimage/png={desktop.name};\n")
    assert Gio.AppInfo.get_default_for_type("image/png", False).get_filename() == str(desktop)
    return receiver.with_suffix(".out")


def check_artwork(window, tmp):
    from tests.gui_input import read_png

    def png(image):
        return image.save_to_bufferv("png", [], [])[1]

    def rows(image):
        width, height = image.get_width(), image.get_height()
        channels, stride = image.get_n_channels(), image.get_rowstride()
        data = image.get_pixels()
        return width, height, channels, [data[y*stride:y*stride+width*channels] for y in range(height)]

    alpha = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 71, 123)
    alpha.fill(0xBB225500)
    alpha.new_subpixbuf(5, 10, 60, 90).fill(0x1276AA33)
    padded = pixels(640, 360, 0x13162AFF)
    padded.new_subpixbuf(140, 0, 360, 360).fill(0x168E99FF)
    padded.new_subpixbuf(160, 60, 250, 160).fill(0xFF8844FF)
    square = pixels(1200, 1200, 0x205AA0FF)
    square.new_subpixbuf(100, 100, 600, 800).fill(0xE29549FF)
    c = window.controller
    for label, data in (("malformed", b"bad"), ("rejected", png(pixels(8193, 2))),
                        ("tiny", png(pixels(1, 1))), ("portrait", jpeg(6)),
                        ("transparent", png(alpha)), ("spotify-like", png(square)),
                        ("youtube-like", png(padded))):
        source = tmp / label
        source.write_bytes(data)
        c.update("one", label, PlaybackState.PLAYING, TrackSnapshot(title=label, artwork_uri=source.as_uri()))
        assert c.card.artwork_pending and window.files.get_n_items() == 1
        until(lambda: not c.card.artwork_pending and window.visible_card() == c.card)
        source.unlink()
        card = window.shown
        valid = label not in ("malformed", "rejected")
        assert bool(card.artwork) == valid
        assert window.files.get_n_items() == 1 + valid
        for action in ("copy-art", "save-art"):
            assert window.lookup_action(action).get_enabled() == valid
        if not valid:
            continue
        if label == "youtube-like":
            assert card.artwork.preview.get_width() == 360
        window.activate_action("win.copy-art", None)
        until(lambda: not window.outputs.pending)
        payload = read_png(window)
        decoded = GdkPixbuf.Pixbuf.new_from_stream(Gio.MemoryInputStream.new_from_data(payload))
        assert rows(decoded) == rows(card.artwork.pixbuf), label
        print("Artwork PNG:", label, decoded.get_width(), decoded.get_height(), len(payload))

    expected = render.compose.__wrapped__(*window.outputs.encoder.key_for(card))[0].save_to_png_bytes()
    window.output(card, False)
    window.output(card, False, artwork=True)
    until(lambda: not window.outputs.pending)
    assert read_png(window) == payload
    window.output(card, False)
    until(lambda: not window.outputs.pending)
    assert read_png(window) == expected.get_data()


def check_output_failures(window):
    jobs = window.outputs
    errors = []
    card = Card(TrackSnapshot(title="Ошибка подготовки"))
    for adapter, method, error in ((render.Thread, "start", RuntimeError("thread limit")),
                                   (Gdk.Texture, "save_to_png_bytes", OSError("codec"))):
        with patch.object(adapter, method, side_effect=error) as fail:
            jobs.request(card, False, errors.append)
            until(lambda: not jobs.pending)
            fail.assert_called_once()
            assert jobs.running is None
    assert errors == [None, None]
    # Native consumers share one output. A rejected clipboard must leave the
    # chooser usable, and a chooser startup error must release the window.
    refused = GLib.Error.new_literal(Gio.io_error_quark(), "private", Gio.IOErrorEnum.FAILED)
    with patch.object(Gdk.Clipboard, "set_content", side_effect=refused) as clipboard, \
            patch.object(Gtk.FileDialog, "save", side_effect=refused) as chooser:
        window.copy("Text")
        window.output(card, False)
        window.output(card, True)
        until(lambda: not jobs.pending and not window.saving)
        assert clipboard.call_count == 2 and chooser.call_count == 1
        assert jobs.running is None and "save" not in window.locks
        assert window.toast.get_title() == "Не удалось выбрать файл"
        window.toast.dismiss()
    results = []
    jobs.request(card, False, results.append)
    assert results[0].png.get_size() > 0
    print("Encoder, clipboard and chooser failure recovery OK")


def check_save(window, tmp):
    check_output_failures(window)
    check_artwork(window, tmp)
    received = png_receiver(tmp)
    for artwork in (False, True):
        save_and_open(window, tmp, received, artwork)


def save_and_open(window, tmp, received, artwork):
    action = "win.save-art" if artwork else "win.save"
    c = window.controller
    source = tmp / "cover-save.png"
    source.write_bytes(jpeg(6))
    track = TrackSnapshot(title="Рассвет", artwork_uri=source.as_uri() if artwork else None)
    c.update("one", "Плеер", PlaybackState.PLAYING, track)
    until(lambda: not c.card.artwork_pending)
    source.unlink()
    until(lambda: window.shown == c.card and window.visible_card() == c.card)
    captured = window.shown
    if artwork:
        expected = Gdk.Texture.new_for_pixbuf(captured.artwork.pixbuf).save_to_png_bytes().get_data()
    else:
        expected = render.compose(*window.outputs.encoder.key_for(captured))[0].save_to_png_bytes().get_data()
    target = tmp / ("обложка.png" if artwork else "карточка.png")
    target.write_bytes(b"original")
    requests = []

    def choose(dialog, parent, cancel, callback):
        requests.append((dialog, callback))

    def respond(path):
        chooser = Mock()
        if path:
            chooser.save_finish.return_value = Gio.File.new_for_path(str(path))
        else:
            chooser.save_finish.side_effect = GLib.Error.new_literal(
                Gtk.dialog_error_quark(), "cancel", Gtk.DialogError.DISMISSED)
        requests[-1][1](chooser, None)

    with patch.object(Gtk.FileDialog, "save", choose):
        window.activate_action(action, None)
        until(lambda: requests)
        assert requests[0][0].get_initial_name() == ("Обложка — Рассвет.png" if artwork else "Рассвет.png")
        assert requests[0][0].get_title() == ("Сохранить обложку" if artwork else "Сохранить карточку")
        assert window._escape(None, Gdk.KEY_Escape, 0, 0)
        assert window.saving and window.get_mapped()
        respond(None)
        assert not window.saving and window.saved_file is None
        window.activate_action(action, None)
        window.output(captured, False, artwork=False)
        c.remove("one")
        assert c.live.status == PlaybackState.DISCONNECTED and window.shown == captured
        until(lambda: not window.outputs.pending)
        assert window.saving and window.shown == captured
        respond(tmp / "missing" / "bad.png")
        until(lambda: window.get_visible_dialog() is not None)
        alert = window.get_visible_dialog()
        assert alert.get_heading() == "Не удалось записать PNG"
        c.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="Ветер"))
        assert window.shown == captured and c.live != captured
        c.remove("one")
        assert not c.state.active_source_id and window.shown == captured
        settings = window.get_settings()
        original = settings.props.gtk_font_name
        try:
            settings.props.gtk_font_name = "Monospace Italic 11"
            alert.set_close_response("choose")
            alert.close()
            until(lambda: len(requests) == 3)
            respond(target.with_suffix(""))
            assert len(requests) == 4 and target.read_bytes() == b"original"
            assert requests[-1][0].get_initial_name() == target.name
            respond(target)
            until(lambda: not window.saving and window.shown == c.live)
        finally:
            settings.props.gtk_font_name = original
    assert target.read_bytes() == expected and window.shown == c.live
    assert not window.shown.held and "save" not in window.locks
    assert window.notice.get_mapped() and window.open_button.get_mapped()
    saved = window.saved_file
    assert saved.get_path() == str(target)

    def delivered():
        until(lambda: received.exists() and received.read_bytes() == bytes(target) + b"\0" + expected)
        received.unlink()

    assert window.open_button.grab_focus()
    window.open_button.emit("clicked")
    delivered()
    assert window.get_focus().is_ancestor(window.menu)
    until(lambda: window.visible_card() == c.live)
    window.activate_action("win.hold", None)
    until(lambda: window.visible_card() == c.card and c.card.held)
    window.feedback("Сохранено", saved_file=saved)
    assert window.open_button.grab_focus()
    window.set_default_size(380, 470)
    until(lambda: not window.notice.get_visible())
    assert window.files.get_n_items() == 1
    assert window.get_focus().is_ancestor(window.menu)
    assert not any(label.get_selection_bounds()[0] for label in window.spread.labels)
    window.menu.popup()
    action = window.edits.get_item_attribute_value(window.edits.get_n_items()-1, "action", None).unpack()
    assert window.activate_action(action, None)
    window.menu.popdown()
    delivered()
    until(lambda: window.visible_card() == c.card and not window.locks)
    assert window.back.grab_focus()
    window.back.emit("clicked")
    window.set_default_size(744, 446)
    until(lambda: window.get_width() == 744 and window.visible_card() == c.live and not window.locks)
    assert window.get_focus().is_ancestor(window.menu)
    target.unlink()
    window.feedback("Сохранено", saved_file=saved)
    window.open_button.emit("clicked")
    until(lambda: window.toast and window.toast.get_title() == "Не удалось открыть PNG. Файл недоступен.")
    window.toast.dismiss()
    c.update("one", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="Далее"))
    assert window.shown == c.live and window.shown.track.title == "Далее" and not received.exists()
