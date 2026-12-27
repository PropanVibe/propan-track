"""Secondary operations always consume the captured card."""

from pathlib import Path
import re

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from propan_track.localization import _, filename
from propan_track import APP_ID, APP_NAME, __version__
from propan_track.rules.export import PreparedExport
from propan_track.services.export import GioFileWriter
from propan_track.ui.actions import name
from propan_track.ui.geometry import (
    ACTION_HEIGHT, COMPACT, DIALOG_WIDTH, FIELD_GAP, GROUP, INSET, RELATED,
)

SOURCE_URL = "https://github.com/PropanVibe/propan-track"
SUPPORT_URL = ""
WING = Path(__file__).resolve().parent / "assets/propan-wing-symbolic.svg"


def _secondary(parent, title, column, focus=None, actions=None):
    # Adw.Dialog is confined to the parent, which can be only 350px tall.
    if parent.secondary_window:
        parent.secondary_window.present()
        return
    window = Adw.Window(application=parent.get_application(), transient_for=parent,
                        modal=True, destroy_with_parent=True, title=title)
    parent.secondary_window = window
    view = Adw.ToolbarView()
    window.set_content(view)
    header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
    dismiss = Gtk.Button(icon_name="window-close-symbolic", tooltip_text=_("Close"),
                         action_name="window.close", css_classes=["circular"])
    header.pack_end(dismiss)
    view.add_top_bar(header)
    scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
    view.set_content(scroll)
    if actions is not None:
        scroll.set_child(column)
        view.add_bottom_bar(actions)
        column.resize(window, header)
    else:
        width = max(DIALOG_WIDTH, min(620, column.measure(Gtk.Orientation.HORIZONTAL, -1).natural))
        scroll.set_child(Adw.Clamp(child=column, maximum_size=width, tightening_threshold=width,
                                   unit=Adw.LengthUnit.PX))
        height = sum(w.measure(Gtk.Orientation.VERTICAL, width).natural for w in (header, column))
        window.set_default_size(width, min(500, height))
    scroll.get_child().set_scroll_to_focus(True)

    def close(_):
        parent.secondary_window = None
        if not parent.cancel.is_cancelled():
            parent.menu.grab_focus()
        return False

    def escape(controller, key, code, state):
        if key != Gdk.KEY_Escape:
            return False
        controller.get_widget().close()
        return True

    keys = Gtk.EventControllerKey()
    keys.connect("key-pressed", escape)
    window.add_controller(keys)
    window.connect("close-request", close)
    window.set_focus(focus or dismiss)
    window.present()
    return window


def _about_row(title, value, *, emblem=None, copy_button=None, on_selection=None):
    row = Adw.WrapBox(child_spacing=RELATED, line_spacing=COMPACT, wrap_policy=Adw.WrapPolicy.NATURAL,
                      margin_top=COMPACT, margin_bottom=COMPACT, margin_start=GROUP, margin_end=GROUP)
    row.append(Gtk.Label(label=title, css_classes=["dim-label"], height_request=34))
    group = Gtk.Box(halign=Gtk.Align.END, hexpand=True, spacing=COMPACT)
    if emblem is not None:
        group.append(emblem)
    label = Gtk.Label(label=value, selectable=copy_button is not None, wrap=emblem is None,
                      wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=["about-value"])
    group.append(label)
    if copy_button is not None:
        label.add_css_class("numeric")
        label.connect("copy-clipboard", lambda *_: on_selection())
        group.append(copy_button)
    row.append(group)
    return row


def _version_button(parent):
    tooltip = _("Copy version")
    button = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text=tooltip,
                        valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
    name(button, tooltip)
    timer = None

    def cancel():
        nonlocal timer
        if timer:
            GLib.source_remove(timer)
            timer = None

    def restore(button):
        nonlocal timer
        timer = None
        button.remove_css_class("version-copied")
        button.set_icon_name("edit-copy-symbolic")
        button.set_tooltip_text(tooltip)
        return GLib.SOURCE_REMOVE

    def unmap(button):
        cancel()
        restore(button)

    def copy(button):
        nonlocal timer
        cancel()
        copied = parent.copy_plain_text(__version__)
        message = _("Version copied") if copied else _("Could not copy the version.")
        if copied:
            button.add_css_class("version-copied")
        else:
            button.remove_css_class("version-copied")
        button.set_icon_name("object-select-symbolic" if copied else "dialog-warning-symbolic")
        button.set_tooltip_text(tooltip if copied else message)
        timer = GLib.timeout_add(1550, restore, button)
        parent._announce(message)

    button.connect("clicked", copy)
    button.connect("unmap", unmap)
    return button


def _wing(scale):
    image = Gtk.Image(pixel_size=20, valign=Gtk.Align.CENTER,
                      accessible_role=Gtk.AccessibleRole.PRESENTATION)
    file = Gio.File.new_for_path(str(WING))

    def render(widget, scale):
        widget.set_from_paintable(Gtk.IconPaintable.new_for_file(file, 20, scale))

    render(image, scale)
    image.connect("notify::scale-factor", lambda widget, _: render(widget, widget.get_scale_factor()))
    return image


def _valid_project_url(value):
    if not isinstance(value, str) or not value or not value.isprintable() or re.search(r'[\s\\<>"{}|^`]', value):
        return False
    if re.match(r"https://[^/?#]*:(?:[/?#]|$)", value, re.I):
        return False
    try:
        uri = GLib.Uri.parse(value, GLib.UriFlags.ENCODED)
    except GLib.Error:
        return False
    host = uri.get_host()
    if uri.get_scheme() != "https" or not host or len(host) > 254 or uri.get_userinfo() is not None:
        return False
    return GLib.hostname_is_ip_address(host) or all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in host.removesuffix(".").split("."))


def _project_links(column):
    candidates = ((_("Source code"), SOURCE_URL), (_("Support the project"), SUPPORT_URL))
    links = [(title, url) for title, url in candidates if _valid_project_url(url)]
    if not links:
        return
    cancel = Gio.Cancellable()
    group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["card"], margin_top=GROUP - COMPACT)
    # Each mapping owns its launches. Never revive a pending callback on remap.
    def unmap(*_):
        nonlocal cancel
        previous, cancel = cancel, Gio.Cancellable()
        previous.cancel()

    group.connect("unmap", unmap)

    def clicked(button, url):
        if not button.get_mapped():
            return
        dialog = button.get_root()

        def failed(message):
            alert = Adw.AlertDialog(heading=message)
            alert.add_response("close", _("Close"))
            alert.present(dialog)

        _launch_uri(dialog, url, cancel, failed)

    for title, url in links:
        if group.get_first_child():
            group.append(Gtk.Separator())
        row = Gtk.Box(spacing=RELATED, margin_start=8, margin_end=8)
        row.append(Gtk.Label(label=title, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                             xalign=0, hexpand=True))
        row.append(Gtk.Image(icon_name="adw-external-link-symbolic",
                             accessible_role=Gtk.AccessibleRole.PRESENTATION))
        button = Gtk.Button(child=row, height_request=ACTION_HEIGHT, css_classes=["flat"])
        name(button, title)
        button.connect("clicked", clicked, url)
        group.append(button)
    column.append(group)


def about(parent):
    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=COMPACT, valign=Gtk.Align.CENTER,
                     margin_top=RELATED, margin_bottom=INSET, margin_start=INSET, margin_end=INSET,
                     css_classes=["about-page"])
    icon = Gtk.Image(icon_name=APP_ID, pixel_size=96, accessible_role=Gtk.AccessibleRole.PRESENTATION)
    # A system hicolor entry outranks a flat search path in a source checkout.
    data = Path(__file__).resolve().parents[2] / "data"
    source_icon = data / f"{APP_ID}.svg"
    if source_icon.is_file():
        # A private theme per dialog retains a native lookup cache per icon.
        file = Gio.File.new_for_path(str(source_icon))
        icon.set_from_paintable(Gtk.IconPaintable.new_for_file(file, 96, parent.get_scale_factor()))
    column.append(Gtk.WindowHandle(child=icon, margin_bottom=RELATED - COMPACT,
                                   accessible_role=Gtk.AccessibleRole.PRESENTATION))
    column.append(Gtk.Label(label=APP_NAME, css_classes=["title-1"], wrap=True,
                            justify=Gtk.Justification.CENTER))
    column.append(Gtk.Label(label=_("Music worth sharing"),
                            wrap=True, max_width_chars=24,
                            justify=Gtk.Justification.CENTER, css_classes=["dim-label"]))

    details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["card"], margin_top=GROUP - COMPACT)
    details.append(_about_row(_("Developer"), "PropanVibe", emblem=_wing(parent.get_scale_factor())))
    details.append(Gtk.Separator())
    details.append(_about_row(_("Version"), __version__, copy_button=_version_button(parent),
                              on_selection=parent._text_intent))
    column.append(details)
    _project_links(column)
    _secondary(parent, _("About"), column)


def shortcut(parent):
    from propan_track.ui.shortcut import ShortcutPage

    if parent.secondary_window:
        parent.secondary_window.present()
        return
    page = ShortcutPage()
    window = _secondary(parent, _("Keyboard shortcut"), page, page.initial_focus, actions=page.actions)
    page.attach(window)


def _size_editor(dialog, title, watch):
    view = dialog.get_child()
    area = title.get_ancestor(Gtk.ScrolledWindow)
    buffer = title.get_buffer()
    pending = False
    last_size = None

    def fit():
        # Include up to three complete display lines, including soft wraps.
        nonlocal pending, last_size
        pending = False
        if not title.get_mapped() or not title.get_width():
            return
        pos = buffer.get_start_iter()
        for _ in range(3):
            if pos.is_end() or (not title.forward_display_line(pos) and not pos.starts_line()):
                height = title.measure(Gtk.Orientation.VERTICAL, -1).minimum
                break
        else:
            height = title.get_iter_location(pos).y
        area.set_min_content_height(height)
        # Fit on opening and scale changes. Keep Apply still while typing.
        size = view.get_width(), title.get_settings().props.gtk_xft_dpi
        if size != last_size:
            last_size = size
            dialog.set_content_height(view.measure(Gtk.Orientation.VERTICAL, view.get_width()).natural)

    def queue_fit(*_):
        # During allocation TextView can still report the previous font size.
        nonlocal pending
        if not pending:
            pending = True
            GLib.idle_add(fit)

    watch(buffer, "changed", queue_fit)
    watch(area.get_vadjustment(), "changed", queue_fit)
    watch(title, "map", queue_fit)


def _title_row(value, watch):
    """Match the two EntryRows while keeping line breaks in a track title."""
    row = Adw.PreferencesRow(title=_("Title"), focusable=False, css_classes=["entry", "title-editor"])
    name(row, row.get_title())
    header = Gtk.Box(css_classes=["header"], valign=Gtk.Align.CENTER)
    row.set_child(header)
    content = Gtk.Box(hexpand=True, css_classes=["editable-area"])
    header.append(content)
    lines = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, valign=Gtk.Align.CENTER)
    label = Gtk.Label(label=row.get_title(), xalign=0, css_classes=["subtitle"])
    lines.append(label)
    title = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
    name(title, row.get_title())
    label.set_mnemonic_widget(title)
    buffer = title.get_buffer()
    buffer.set_text(value)
    buffer.place_cursor(buffer.get_start_iter())
    # A scrollbar would impose its own minimum height on a one-line entry.
    lines.append(Gtk.ScrolledWindow(child=title, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vscrollbar_policy=Gtk.PolicyType.EXTERNAL))
    overlay = Gtk.Overlay(child=lines, hexpand=True)
    empty = Gtk.Label(label=row.get_title(), xalign=0, css_classes=["dim-label"],
                      can_target=False, accessible_role=Gtk.AccessibleRole.PRESENTATION)
    overlay.add_overlay(empty)
    content.append(overlay)
    pencil = Gtk.Image(icon_name="document-edit-symbolic", css_classes=["edit-icon"],
                       valign=Gtk.Align.CENTER, accessible_role=Gtk.AccessibleRole.PRESENTATION)
    content.append(pencil)

    def update(*_):
        focused = bool(title.get_state_flags() & Gtk.StateFlags.FOCUSED)
        (row.add_css_class if focused else row.remove_css_class)("focused")
        # Reserve the icon's space so changing focus cannot rewrap the title.
        pencil.set_opacity(0 if focused else 1)
        placeholder = not focused and not buffer.get_char_count()
        empty.set_visible(placeholder)
        label.set_opacity(0 if placeholder else 1)

    click = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
    watch(click, "pressed", lambda *_: title.grab_focus())
    row.add_controller(click)
    watch(title, "state-flags-changed", update)
    watch(buffer, "changed", update)
    update()
    return row, title


def edit(parent, card):
    dialog = Adw.Dialog(title=_("Edit details"), content_width=DIALOG_WIDTH)
    view = Adw.ToolbarView()
    parent.freeze(dialog)
    dialog.connect("closed", parent.release)

    handlers = []

    def watch(widget, signal, callback):
        handlers.append((widget, widget.connect(signal, callback)))

    def detached(widget, _):
        # Adwaita still uses the dialog during its closing animation. Release
        # the callbacks and the captured card once the host removes it.
        if widget.get_parent() is None:
            for source, handler in handlers:
                source.disconnect(handler)
            handlers.clear()

    dialog.connect("notify::parent", detached)
    dialog.set_child(view)
    view.add_top_bar(Adw.HeaderBar())
    scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                 propagate_natural_height=True)
    view.set_content(scroll)
    group = Adw.PreferencesGroup()
    fields = []
    track = card.track
    original = (track.title or "", track.original_artists, track.album or "")
    row, title = _title_row(original[0], watch)
    group.add(row)
    buffer = title.get_buffer()
    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=FIELD_GAP,
                     margin_start=INSET, margin_end=INSET)
    column.append(group)
    column.append(Gtk.Label(label=_("Changes apply only to this card."),
                            xalign=0, wrap=True, css_classes=["caption"]))
    scroll.set_child(column)
    scroll.get_child().set_scroll_to_focus(True)
    for field, value in zip((_("Artist"), _("Album")), original[1:]):
        entry = Adw.EntryRow(title=field, text=value)
        # EntryRow contains both a placeholder and a floating label.
        entry.reset_relation(Gtk.AccessibleRelation.LABELLED_BY)
        name(entry, field)
        group.add(entry)
        fields.append(entry)
    save = Gtk.Button(label=_("Apply"), height_request=ACTION_HEIGHT,
                      margin_start=INSET, margin_end=INSET, margin_top=RELATED, margin_bottom=INSET,
                      css_classes=["suggested-action", "primary"])
    view.add_bottom_bar(save)

    def contents():
        return (buffer.get_text(*buffer.get_bounds(), True), *(f.get_text() for f in fields))

    def valid(*_):
        values = tuple(value.strip() for value in contents())
        save.set_sensitive(any(values[:2]) and values != original)

    def submit(_):
        parent.controller.edit(card, *contents())
        dialog.close()

    _size_editor(dialog, title, watch)
    watch(buffer, "changed", valid)
    for entry in fields:
        watch(entry, "changed", valid)
    watch(save, "clicked", submit)
    valid()
    dialog.set_focus(title)
    dialog.present(parent)


def open_uri(parent, uri):
    _launch_uri(parent, uri, parent.cancel, parent.feedback)


def _launch_uri(parent, uri, cancel, feedback):
    def failed():
        if not cancel.is_cancelled():
            feedback(_("Could not open the browser"))

    def finish(launcher, result):
        try:
            if not launcher.launch_finish(result):
                failed()
        except GLib.Error:
            failed()

    try:
        Gtk.UriLauncher(uri=uri).launch(parent, cancel, finish)
    except GLib.Error:
        failed()


def open_file(parent, target):
    """Launch only the file captured by this particular successful write."""
    def launched(launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error as error:
            if not error.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                parent.feedback(_("Could not open the PNG. Check your image viewer."))

    def checked(file, result):
        try:
            file.query_info_finish(result)
        except GLib.Error:
            parent.feedback(_("Could not open the PNG. The file is unavailable."))
            return
        if not parent.cancel.is_cancelled():
            Gtk.FileLauncher(file=target).launch(parent, parent.cancel, launched)

    target.query_info_async("standard::type", Gio.FileQueryInfoFlags.NONE,
                            GLib.PRIORITY_DEFAULT, parent.cancel, checked)


def publish(clipboard, output):
    provider = Gdk.ContentProvider.new_union([
        Gdk.ContentProvider.new_for_bytes("image/png", output.png),
        Gdk.ContentProvider.new_for_value(output.image),
    ])
    try:
        return clipboard.set_content(provider)
    except GLib.Error:
        return False


class SaveDialog:
    """Keep the prepared output and destination through consent and retry."""

    def __init__(self, parent, card, output, *, artwork=False):
        self.artwork = artwork
        self.parent = parent
        self.folder = None
        self.operation = PreparedExport(output.png, filename(card.track, artwork=artwork))
        self.writer = GioFileWriter(parent.cancel)
        if output.abbreviated:
            alert = Adw.AlertDialog(heading=_("PNG preview"),
                                    body=_("The text on the card is shortened. You can copy the full text separately."))
            alert.set_extra_child(Gtk.Picture(paintable=output.image, height_request=140))
            self._prompt(alert, _("Save…"))
        else:
            self.choose()

    def _prompt(self, alert, label):
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("choose", label)
        alert.set_close_response("cancel")
        alert.connect("response", lambda _, response: self.choose() if response == "choose"
                      else self.cancel())
        alert.present(self.parent)

    def choose(self, title=None):
        if self.parent.cancel.is_cancelled():
            return
        title = title or (_("Save cover art") if self.artwork else _("Save card"))
        png = Gtk.FileFilter(name="PNG")
        png.add_mime_type("image/png")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(png)
        dialog = Gtk.FileDialog(title=title, initial_name=self.operation.name, initial_folder=self.folder,
                                filters=filters, default_filter=png)

        answered = False

        def respond(chooser, result):
            nonlocal answered
            if not answered:
                answered = True
                self.chosen(chooser, result)

        try:
            dialog.save(self.parent, self.parent.cancel, respond)
        except GLib.Error:
            self.cancel()
            self.parent.feedback(_("Could not select a file"))

    def chosen(self, chooser, result):
        try:
            target = chooser.save_finish(result)
        except GLib.Error as error:
            if not error.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                self.parent.feedback(_("Could not select a file"))
            self.cancel()
            return
        if not target or self.parent.cancel.is_cancelled():
            self.cancel()
            return
        self.folder = target.get_parent()
        if not self.operation.select(target, target.get_basename() or self.operation.name):
            # This chooser may have confirmed overwrite for a different path.
            # Ask native GTK about the final path, preserving folder and name.
            self.choose(_("Confirm PNG file name"))
            return
        self.operation.write(self.writer, self.written)

    def cancel(self):
        self.operation.cancel()
        if not self.parent.cancel.is_cancelled():
            self.parent.saved()

    def written(self, success, target):
        if self.parent.cancel.is_cancelled():
            return
        if success:
            message = _("Cover art saved") if self.artwork else _("Card saved")
            try:
                self.parent.feedback(message, timeout=12, saved_file=target)
            finally:
                self.parent.saved()
        else:
            self._prompt(Adw.AlertDialog(heading=_("Could not write the PNG"),
                                         body=_("Check the file name and write permissions or choose another folder.")),
                         _("Choose file…"))
