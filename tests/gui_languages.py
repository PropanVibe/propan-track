"""Native input and layout checks for each supported desktop language."""

from dataclasses import replace
import locale
import os
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from propan_track import __version__
from propan_track.core.models import PlaybackState as P, TrackSnapshot as T
from propan_track.services.shortcut import BUILTINS, _action
from propan_track.ui import dialogs
from tests import gui_about, locale_labels
from tests.gui_input import read_clipboard, read_png, walk
from tests.locale_labels import DEVELOPER, EDIT, PLAY, SLOGAN, VERSION_COPY, VERSION_DONE, expected
from tests.native import XTest, pixels, settle, until


def check_language(w, c, tmp, geometry):
    x = XTest()
    lang = os.environ["LC_ALL"][:2]
    print("locale", locale.setlocale(locale.LC_MESSAGES), GLib.get_language_names(),
          "GTK", GLib.dgettext("gtk40", "Close"), "GNOME", _action(BUILTINS[1], "close"))
    assert locale.setlocale(locale.LC_MESSAGES).startswith(lang)
    assert GLib.dgettext("gtk40", "Close") == expected("Close", "Закрыть", "Schließen", "Cerrar", "Fermer")
    Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(Path("data").resolve()))
    assert not w.text.get_sensitive() and not w.lookup_action("save").get_enabled()
    assert w.spread.labels[1].get_text() == expected(
        "Nothing playing", "Ничего не играет", "Keine Wiedergabe",
        "No hay nada en reproducción", "Aucune lecture en cours")
    settings = w.get_settings()
    art = tmp / "sample.png"
    cover = pixels(240, 240, 0x245481FF)
    cover.new_subpixbuf(50, 50, 140, 140).fill(0xF7BD78FF)
    cover.savev(str(art), "png", [], [])
    track = T(title="Aube", artists=("Élan",), album="Horizon", source_uri="https://example.org/a",
              artwork_uri=art.as_uri())
    contrast = int(w.spread.style.get_high_contrast())

    def shot(label):
        folder = os.getenv("TRACK_TEST_GALLERY")
        if folder:
            settle(90)
            path = Path(folder) / lang
            path.mkdir(parents=True, exist_ok=True)
            x.save_frame(x.frame((0, 0, *x.size)), path / f"{contrast}-{label}.png")

    def tap(code):
        x.tap(code)
        settle(90)

    def labels(widget):
        return [l for l in walk(widget) if isinstance(l, Gtk.Label) and l.get_mapped() and l.get_text()]

    def check_labels(widget):
        for label in labels(widget):
            layout = label.get_layout()
            size = layout.get_pixel_size()
            assert not layout.is_ellipsized(), label.get_text()
            assert size[0] <= label.get_width()+1 and size[1] <= label.get_height()+1, (
                label.get_text(), size, label.get_width(), label.get_height())

    def menu(button, name, index=None):
        popup = button.get_popover()
        target = button.get_last_child() if button in w.actions.buttons else button
        target.grab_focus()
        tap(36)
        until(lambda: popup.get_mapped() and labels(popup))
        check_labels(popup)
        values = [l.get_text() for l in labels(popup)]
        print("menu", name, values)
        shot(name)
        if index is None:
            tap(9)
        else:
            for step in range(index):
                tap(116)
            assert values[index] in [l.get_text() for l in labels(w.get_focus())]
            tap(36)
        until(lambda: not popup.get_visible())
        return values

    def resize(width, height):
        w.set_default_size(width, height)
        until(lambda: (w.get_width(), w.get_height()) == (width, height))
        settle(75)
        geometry(w)
        if w.brand.get_mapped():
            print("brand", w.get_width(), w.brand.compute_bounds(w)[1].get_center().x, w.source_status.get_text())
        adj = w.scroll.get_hadjustment()
        assert adj.get_upper() <= adj.get_page_size() + 1
        for label in (w.static_status, w.source_status, w.back_label, w.compact_status):
            if label.get_mapped():
                check_labels(label)
        print("layout", scale, width, height, "portrait", w.spread.portrait, "row",
              w.actions.row_width(), "stacked", w.actions.stacked, "buttons", w.actions.get_height())

    try:
        until(w.is_active)
        shot("empty")
        c.update("one", "Player", P.PLAYING, T(title="Aube"))
        until(lambda: w.shown.usable)
        assert not w.lookup_action("save-art").get_enabled() and not w.spread.labels[2].get_mapped()
        assert w.files.get_n_items() == 1
        shot("disc")
        for state, status in ((P.PAUSED, expected("Paused", "Пауза", "Pausiert", "En pausa", "En pause")),
                              (P.STOPPED, expected("Stopped", "Остановлено", "Gestoppt", "Detenido", "À l’arrêt")),
                              (P.PLAYING, PLAY)):
            c.update("one", "Player", state, track)
            until(lambda: w.shown.status == state and w.shown.can_export_artwork)
            assert w.static_status.get_text() == status + " ·"
        c.update("two", "Radio", P.PAUSED, T(title="Beta"))
        until(w.sources.get_mapped)
        assert w.lookup_action("copy-art").get_enabled()
        for scale in (100, 125, 150, 200):
            settings.props.gtk_xft_dpi = round(98304*scale/100)
            settle()
            for size in ((660, 400), (440, 400), (440, 559), (440, 560), (440, 561),
                         (440, 800), (1000, 500)):
                resize(*size)
                if scale in (125, 200) and size in ((440, 800), (1000, 500), (440, 400)):
                    shot(f"{scale}-{size[0]}x{size[1]}")
            edge = w.actions.row_width() + 48
            for width in (edge-1, edge, edge+24):
                if 440 <= width <= 1000:
                    resize(width, 460)
        resize(440, 400)
        c.update("one", "Player", P.PLAYING, replace(track, title="Aube 🌅 風 " * 120))
        settle()
        geometry(w)
        assert w.spread.labels[1].get_selectable() and not w.spread.labels[1].get_layout().is_ellipsized()
        shot("long")
        c.update("one", "Player", P.PLAYING, track)
        until(lambda: w.shown.can_export_artwork and w.shown.track.title == track.title)
        w.maximize()
        until(lambda: w.is_maximized() and w.get_width() == x.size[0])
        settle()
        geometry(w)
        menu(w.sources, "sources")
        menu(w.image, "image")
        formats = menu(w.text, "text", 0)
        assert formats[:2] == [
            expected("Text with link", "Текст со ссылкой", "Text mit Link", "Texto con enlace", "Texte avec lien"),
            expected("Copy link", "Копировать ссылку", "Link kopieren", "Copiar enlace", "Copier le lien")]
        assert read_clipboard(w) == "Élan — Aube\nhttps://example.org/a"
        w.image.get_child().get_parent().grab_focus()
        tap(36)
        until(lambda: w.get_clipboard().get_formats().contain_mime_type("image/png"))
        assert read_png(w).startswith(b"\x89PNG")
        for key, index in (("about", 3), ("shortcut", 2), ("edit", 1)):
            options = menu(w.menu, "main", index)
            assert options[1] == EDIT + "…"
            until(lambda: w.secondary_window or w.get_visible_dialog())
            dialog = w.secondary_window or w.get_visible_dialog()
            settle(250)
            print("dialog", key, dialog.get_title(), dialog.get_width(), dialog.get_height())
            check_labels(dialog)
            if key == "shortcut":
                from propan_track.ui.shortcut import ShortcutPage
                page = next(item for item in walk(dialog) if isinstance(item, ShortcutPage))
                until(lambda: page.session is not None)
                if not page.session.granted:
                    tap(36)  # Allow in the private nested Shell only.
                until(lambda: page.session.granted and page.field.has_focus())
                settle()
                check_labels(dialog)
            if key == "about":
                tap(23)
                assert dialog.get_focus().get_text() == __version__
                assert {"PropanVibe", SLOGAN, DEVELOPER} <= {l.get_text() for l in labels(dialog)}
                source_button, = gui_about.check_signature(dialog)
                tap(23)
                copy_version = dialog.get_focus()
                assert copy_version.get_tooltip_text() == VERSION_COPY
                shot("about-focus")
                assert copy_version.get_icon_name() == "edit-copy-symbolic"
                with patch.object(w, "_announce", wraps=w._announce) as announce:
                    tap(36)
                    until(lambda: copy_version.get_icon_name() == "object-select-symbolic")
                    announce.assert_called_once_with(VERSION_DONE)
                assert copy_version.has_css_class("version-copied")
                assert VERSION_DONE not in [l.get_text() for l in labels(dialog)]
                assert copy_version.get_tooltip_text() == VERSION_COPY
                assert read_clipboard(dialog) == __version__
                assert dialog.get_focus() is copy_version
                tap(23)
                assert dialog.get_focus() is source_button
                check_labels(dialog)
            shot(key)
            tap(9)
            until(lambda: not w.secondary_window and not w.get_visible_dialog())
            until(w.is_active)
            if key == "about":
                with patch.multiple(dialogs, SOURCE_URL=gui_about.SOURCE, SUPPORT_URL=gui_about.SUPPORT):
                    w.activate_action("win.about", None)
                dialog = w.secondary_window
                until(dialog.is_active)
                # Mutter can still be acknowledging the initial configure at activation.
                settle(250)
                dialog.set_default_size(360, 340)
                until(lambda: (dialog.get_width(), dialog.get_height()) == (360, 340))
                settle()
                check_labels(dialog)
                buttons = gui_about.check_signature(dialog, [locale_labels.SOURCE_CODE, locale_labels.SUPPORT])
                tap(23)
                tap(23)
                for button in buttons:
                    tap(23)
                    assert dialog.get_focus() is button
                print("About 360x340", [button.get_child().get_first_child().get_text() for button in buttons])
                shot("about-test-links")
                tap(9)
                until(w.is_active)
        menu(w.menu, "before-hold", 0)
        until(lambda: w.shown.held)
        c.update("one", "Player", P.PLAYING, T(title="Next"))
        settle()
        assert w.shown.track.title == "Aube" and w.back.get_mapped()
        w.unmaximize()
        until(lambda: not w.is_maximized())
        resize(440, 400)
        shot("held")
        w.back.grab_focus()
        tap(36)
        until(lambda: w.shown.track.title == "Next")
        print("Native localized UI PASS", lang, contrast)
    finally:
        x.close()
