"""One foreground capture field; GNOME registration stays in the service."""

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from propan_track.localization import _
from propan_track.rules.shortcut import DraftKind, Reason, ShortcutEdit, ShortcutError, Status, Verdict
from propan_track.services.shortcut import MOD, REQUIRED, SUPPORTED, Shortcut
from propan_track.ui.shortcut_text import message
from propan_track.ui.geometry import (
    ACTION_GAP, ACTION_HEIGHT, COMPACT, DIALOG_WIDTH, FOOTER_GAP, INSET, RELATED,
)

MODIFIERS = (
    (MOD.SUPER_MASK, "Super", Gdk.KEY_Super_L, Gdk.KEY_Super_R),
    (MOD.CONTROL_MASK, "Ctrl", Gdk.KEY_Control_L, Gdk.KEY_Control_R),
    (MOD.ALT_MASK, "Alt", Gdk.KEY_Alt_L, Gdk.KEY_Alt_R),
    (MOD.SHIFT_MASK, "Shift", Gdk.KEY_Shift_L, Gdk.KEY_Shift_R),
)
ACTIVATE = (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space)
RECORD = message(Reason.RECORD)
LAYOUT = Reason.LAYOUT
PROMPT = _("Press a keyboard shortcut")
DENIED = message(Reason.DENIED)
UNASSIGNED = _("Unassigned")


GUIDANCE = Verdict()


def modifiers(state):
    return [name for mask, name, *_ in MODIFIERS if state & mask]


def capture(display, key, code, group, state):
    mods = state & Gtk.accelerator_get_default_mod_mask()
    if not mods & REQUIRED:
        raise ShortcutError(Reason.ADD_MODIFIER)
    ok, base, _, level, _ = display.translate_key(code, MOD(0), group)
    if not ok or level:
        raise ShortcutError(LAYOUT)
    lower = Gdk.keyval_to_lower
    if lower(key) != lower(base):
        shifted, symbol, _, shift_level, _ = display.translate_key(code, MOD.SHIFT_MASK, group)
        if not (mods & MOD.SHIFT_MASK and Gdk.KEY_0 <= base <= Gdk.KEY_9
                and shifted and shift_level == 1 and symbol == key):
            raise ShortcutError(LAYOUT)
    char = chr(Gdk.keyval_to_unicode(base)).lower()
    if "а" <= char <= "я" or char == "ё":
        ok, entries, values = display.map_keycode(code)
        latin = {v for e, v in zip(entries, values) if e.level == 0 and Gdk.KEY_a <= v <= Gdk.KEY_z}
        if not ok or len(latin) != 1:
            raise ShortcutError(LAYOUT)
        base, = latin
    elif char.isalpha() and not char.isascii():
        raise ShortcutError(LAYOUT)
    if not (Gdk.KEY_a <= lower(base) <= Gdk.KEY_z or Gdk.KEY_0 <= base <= Gdk.KEY_9
            or Gdk.KEY_F1 <= base <= Gdk.KEY_F12):
        raise ShortcutError(Reason.RECORD)
    return Gtk.accelerator_name(lower(base), mods)


def binding_parts(binding, display):
    ok, key, mask = Gtk.accelerator_parse(binding)
    if not ok:
        return [binding]
    keyboard = display.get_default_seat().get_keyboard()
    group = keyboard.props.active_layout_index if keyboard else 0
    mapped, entries = display.map_keyval(key)
    codes = {e.keycode for e in entries if e.level == 0} if mapped else set()
    if len(codes) == 1:
        translated, local, *_ = display.translate_key(codes.pop(), MOD(0), group)
        if translated:
            key = local
    name = Gtk.accelerator_get_label(key, MOD(0))
    return modifiers(mask) + [name.upper() if len(name) == 1 else name]


class CaptureSession:
    """A request is not a grant. Restore even a late grant outside the field."""

    def __init__(self, surface, changed):
        self.surface, self.changed = surface, changed
        self.active = self.granted = False
        self.timer = 0
        self.handler = surface.connect("notify::shortcuts-inhibited", self._notify)

    def begin(self, *, retry=False):
        if self.active:
            if not retry or self.granted:
                return
            self.end()
        self.active = True
        self.timer = GLib.timeout_add(1800, self._timeout)
        try:
            self.surface.inhibit_system_shortcuts(None)
            self._notify()
        except (GLib.Error, TypeError):
            self.end()
            self.changed(False, True)

    def _timeout(self):
        self.timer = 0
        if self.active and not self.granted:
            self.changed(False, True)
        return GLib.SOURCE_REMOVE

    def _notify(self, *_):
        granted = self.surface.get_property("shortcuts-inhibited")
        if granted and not self.active:
            self.surface.restore_system_shortcuts()
            return
        previous, self.granted = self.granted, bool(granted and self.active)
        if self.granted and self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.changed(self.granted, previous and not self.granted)

    def end(self):
        self.active = self.granted = False
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.surface.restore_system_shortcuts()

    def close(self):
        self.end()
        self.surface.disconnect(self.handler)


def label(text="", *classes):
    return Gtk.Label(label=text, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                     justify=Gtk.Justification.CENTER, css_classes=classes)


def keycap(text):
    return label(text, "card", "heading", "shortcut-key")


def peers():
    return Adw.WrapBox(child_spacing=ACTION_GAP, line_spacing=ACTION_GAP,
                       wrap_policy=Adw.WrapPolicy.NATURAL, line_homogeneous=True)


class ShortcutPage(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=COMPACT, valign=Gtk.Align.START,
                         css_classes=["shortcut-page"], margin_top=COMPACT, margin_bottom=FOOTER_GAP,
                         margin_start=INSET, margin_end=INSET)
        self.adapter = None
        self.edit = ShortcutEdit()
        self.raw_draft = self.parts = None
        self.closed = False
        self.down = {}
        self.main_code = None
        self.modifiers_outside = set()
        self.handlers = {}
        self.connections = []
        self.check_id = self.arm_id = 0
        self.retry_arm = False
        self.session = None
        self.verdict = GUIDANCE

        self.feedback = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.reason = label(RECORD, "dim-label")
        self.reason.set_vexpand(True)
        self.feedback.append(self.reason)
        self.settings = Gtk.Button(child=label(_("Keyboard settings"), "body"), halign=Gtk.Align.CENTER,
                                   css_classes=["flat", "accent", "shortcut-settings"], visible=False)
        self.feedback.append(self.settings)
        self.append(self.feedback)
        self.field = Gtk.Frame(focusable=True, css_classes=["shortcut-capture"],
                               margin_top=RELATED - COMPACT)
        self.caps = Adw.WrapBox(align=0.5, child_spacing=COMPACT, line_spacing=COMPACT,
                                wrap_policy=Adw.WrapPolicy.NATURAL,
                                accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self.empty = Gtk.Box(spacing=COMPACT, halign=Gtk.Align.CENTER, css_classes=["dim-label"])
        self.empty.append(Gtk.Image(icon_name="input-keyboard-symbolic", pixel_size=INSET,
                                    accessible_role=Gtk.AccessibleRole.PRESENTATION))
        self.empty.append(label(UNASSIGNED))
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=COMPACT,
                          valign=Gtk.Align.CENTER, margin_top=RELATED, margin_bottom=RELATED,
                          margin_start=RELATED, margin_end=RELATED)
        content.append(self.empty)
        content.append(self.caps)
        self.field.set_child(content)
        self.field.update_property([Gtk.AccessibleProperty.LABEL], [PROMPT])
        self.append(self.field)
        self.disable = Gtk.Button(child=label(_("Disable shortcut"), "body"),
                                  css_classes=["flat", "shortcut-disable"],
                                  halign=Gtk.Align.CENTER)
        self.append(self.disable)
        self.actions = peers()
        self.actions.set_margin_start(INSET)
        self.actions.set_margin_end(INSET)
        self.actions.set_margin_bottom(INSET)
        self.cancel = Gtk.Button(label=_("Cancel"), hexpand=True, height_request=ACTION_HEIGHT)
        self.apply = Gtk.Button(label=_("Apply"), hexpand=True, height_request=ACTION_HEIGHT,
                                css_classes=["suggested-action"], sensitive=False)
        sizes = self.sizes = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.BOTH)
        for button in (self.cancel, self.apply):
            sizes.add_widget(button)
            self.actions.append(button)
        self.initial_focus = self.field
        self._connect(self.cancel, "clicked", lambda *_: self.get_root().close())
        self._connect(self.apply, "clicked", self._commit)
        self._connect(self.disable, "clicked", self._disable)
        self._connect(self.settings, "clicked", self._open_settings)
        self._connect(self, "unmap", self._stop)
        click = Gtk.GestureClick()
        self._connect(click, "pressed", self._clicked)
        self.field.add_controller(click)
        focus = Gtk.EventControllerFocus()
        self._connect(focus, "enter", self._queue_arm)
        self._connect(focus, "leave", self._leave)
        self.field.add_controller(focus)
        self._set(self._check())

    @property
    def status(self):
        return self.edit.current or Status()

    @property
    def candidate(self):
        return self.edit.draft.binding

    @property
    def observed(self):
        return self.edit.draft.kind in (DraftKind.REPLACEMENT, DraftKind.DISABLE)

    @property
    def stale(self):
        return self.edit.stale

    @property
    def locked(self):
        return self.edit.locked

    def attach(self, window):
        self.keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        self._connect(self.keys, "key-pressed", self.key_pressed)
        self._connect(self.keys, "key-released", self._released)
        window.add_controller(self.keys)
        self.session = CaptureSession(window.get_surface(), self._inhibited)
        self._connect(window, "notify::is-active", self._focus_changed)
        self._connect(window, "close-request", self._stop)
        keyboard = self.get_display().get_default_seat().get_keyboard()
        for name in ("layout-names", "active-layout-index"):
            if keyboard and keyboard.find_property(name):
                self._connect(keyboard, "notify::" + name, self._keymap_changed)
        self._queue_arm()

    def _connect(self, obj, signal, callback):
        self.connections.append((obj, obj.connect(signal, callback)))

    def _disconnect(self):
        for obj, *ids in self.handlers.values():
            for handler in ids:
                obj.disconnect(handler)
        self.handlers.clear()

    def _stop(self, *_):
        if self.closed:
            return False
        self.closed = True
        if self.session:
            self.session.close()
        self.down.clear()
        self.modifiers_outside.clear()
        self._disconnect()
        for obj, handler in self.connections:
            obj.disconnect(handler)
        self.connections.clear()
        if self.keys.get_widget():
            self.keys.get_widget().remove_controller(self.keys)
        for name in ("check_id", "arm_id"):
            if value := getattr(self, name):
                GLib.source_remove(value)
                setattr(self, name, 0)
        return False

    def _watch(self, obj):
        path = obj.props.path
        if path not in self.handlers:
            self.handlers[path] = (obj, obj.connect("changed", self._changed),
                                   obj.connect("writable-changed", self._changed))

    def _changed(self, *_):
        self.edit.invalidate()
        if not self.check_id and not self.closed:
            self.check_id = GLib.idle_add(self._pending)
            self._sensitivity()

    def _pending(self):
        self.check_id = 0
        self._disconnect()
        self._set(self._check())

    def _check(self, *, force=False):
        try:
            if not self.adapter:
                self.adapter = Shortcut()
            return self.edit.check(self.adapter, self._watch, force=force)
        except ShortcutError as error:
            self.edit.unknown = error.reason
            return Verdict(error.reason, warning=True, context=error.context)
        except (GLib.Error, OSError):
            self.edit.unknown = Reason.INCOMPLETE
            return Verdict(Reason.INCOMPLETE, warning=True)

    def _keymap_changed(self, *_):
        self._display()
        self._set(self._check(force=True))

    def _set(self, verdict, announce=True):
        self.verdict = verdict
        self.disable.set_visible(self.status.listed)
        # The flat Disable action already pads its label above and below.
        self.set_margin_bottom(COMPACT if self.status.listed else FOOTER_GAP)
        self._display(held=self._held() if self.down and not self.main_code else None)
        self._sensitivity()
        text = message(verdict.reason, verdict.context)
        self.settings.set_visible(self.locked or bool(self.status.problem) or bool(self.edit.unknown)
                                  or verdict.reason == Reason.DENIED)
        self.reason.set_css_classes(["warning" if verdict.warning else "dim-label"])
        if text == self.reason.get_text():
            return
        self.reason.set_text(text)
        if announce:
            self._announce(text)

    def _announce(self, text):
        context = self.get_at_context()
        if self.get_mapped() and context and context.__gtype__.name != "GtkTestATContext":
            self.announce(text, Gtk.AccessibleAnnouncementPriority.MEDIUM)

    def _display(self, held=None):
        if held is not None:
            parts = modifiers(held)
        elif self.candidate:
            parts = binding_parts(self.candidate, self.get_display())
        else:
            parts = self.raw_draft or []
        if parts != self.parts:
            self.parts = parts
            while child := self.caps.get_first_child():
                self.caps.remove(child)
            self.empty.set_visible(not parts)
            self.caps.set_visible(bool(parts))
            self.caps.set_css_classes(["compact"] if len(parts) == 5 else [])
            for index, part in enumerate(parts):
                # A wrapped separator belongs with the key that follows it.
                key = Gtk.Box(spacing=COMPACT)
                if index:
                    key.append(label("+", "dim-label"))
                key.append(keycap(part))
                self.caps.append(key)
            self.display_text = " + ".join(parts) or UNASSIGNED
            self.field.update_property([Gtk.AccessibleProperty.DESCRIPTION], [self.display_text])

    def resize(self, window, header):
        line = self.create_pango_layout("А").get_pixel_size().height
        # Reserve one row of native keys, even while empty.
        cap_height = keycap("Super").measure(Gtk.Orientation.VERTICAL, -1).natural
        self.field.set_size_request(-1, 2 * RELATED + cap_height)
        self.feedback.set_size_request(-1, 2 * line)
        width = max(DIALOG_WIDTH, min(620, 20 * line))
        height = sum(w.measure(Gtk.Orientation.VERTICAL, width).natural for w in (header, self, self.actions))
        window.set_default_size(width, height)

    @property
    def ready(self):
        return (not self.closed and self.verdict.allowed and self.observed and not self.down
                and not self.modifiers_outside and not self.main_code and not self.check_id
                and not self.locked and not self.stale)

    def _sensitivity(self):
        inactive = (self.closed or self.down or self.modifiers_outside or self.main_code
                    or self.check_id or self.locked or self.stale or self.edit.unknown)
        self.apply.set_sensitive(self.ready)
        self.disable.set_sensitive(self.edit.can_disable and not inactive)

    def _disable(self, *_):
        if (self.edit.can_disable and not self.closed and not self.down and not self.modifiers_outside
                and not self.main_code and not self.check_id):
            self.edit.disable()
            self.raw_draft = None
            self._display()
            self._set(self._check())
            self.field.grab_focus()

    def _commit(self, button):
        window = self.get_root()
        keyboard = self.get_display().get_default_seat().get_keyboard()
        if (not self.ready or not window.is_active() or not button.get_mapped()
                or keyboard and keyboard.get_modifier_state() & SUPPORTED):
            return
        self._leave()
        try:
            success, verdict = self.edit.commit(self.adapter, self._watch)
        except (GLib.Error, OSError):
            success, verdict = False, Verdict(Reason.FAILED, warning=True)
        if success:
            window.close()
        else:
            self._set(verdict)

    def _open_settings(self, *_):
        self._leave()
        try:
            Gio.Subprocess.new(["gnome-control-center", "keyboard"], Gio.SubprocessFlags.NONE)
        except GLib.Error:
            self._set(Verdict(Reason.OPEN_SETTINGS))

    def _clicked(self, *_):
        self.field.grab_focus()
        self._set(self._check(force=True))
        self._queue_arm(retry=True)

    def _queue_arm(self, *_, retry=False):
        self.retry_arm |= retry
        if not self.closed and not self.arm_id:
            self.arm_id = GLib.idle_add(self._arm)

    def _arm(self):
        self.arm_id = 0
        window = self.get_root()
        if (not self.closed and self.session and self.field.has_focus() and self.get_mapped()
                and window.is_active()):
            keyboard = self.get_display().get_default_seat().get_keyboard()
            # A held menu opener must be released before the first capture.
            self.waiting = bool(keyboard and keyboard.get_modifier_state() & SUPPORTED)
            window.set_focus_visible(True)
            self.session.begin(retry=self.retry_arm)
        self.retry_arm = False
        return GLib.SOURCE_REMOVE

    def _inhibited(self, granted, failed):
        if self.closed:
            return
        if failed:
            if self.down:
                self.edit.invalid(Reason.DENIED, preserve=True)
            self.down.clear()
            self.main_code = None
            self._set(Verdict(Reason.DENIED, warning=True))
        elif granted:
            self._set(self._check(force=True))

    def _leave(self, *_, clear=False):
        if self.session:
            self.session.end()
        # Keep release guards when moving to a button in this window.
        # A departed window may never receive the corresponding releases.
        if clear:
            self.down.clear()
            self.modifiers_outside.clear()
            self.main_code = None
        self._display()
        self._sensitivity()

    def _focus_changed(self, window, _):
        if window.is_active():
            self._set(self._check(force=True))
            self._queue_arm()
        else:
            self._leave(clear=True)

    def _held(self):
        state = MOD(0)
        for mask, name, left, right in MODIFIERS:
            if left in self.down.values() or right in self.down.values():
                state |= mask
        return state

    def _released(self, controller, key, code, state):
        self.modifiers_outside.discard(code)
        self.down.pop(code, None)
        remaining = state & SUPPORTED
        for mask, name, left, right in MODIFIERS:
            if key in (left, right) and not self._held() & mask:
                remaining &= ~mask
        if not remaining:
            self.waiting = False
        if self.down or remaining:
            if not self.main_code and self.down:
                self._display(held=self._held() | remaining)
        elif self.main_code:
            self.main_code = None
            self._set(self._check() if self.observed else self.verdict, announce=False)
            if self.observed:
                self._display()
                text = self.display_text
                if self.verdict.warning:
                    text = _("{keys}. {warning}").format(
                        keys=text, warning=message(self.verdict.reason, self.verdict.context))
                self._announce(text)
        else:
            self._display()
        self._sensitivity()

    def key_pressed(self, controller, key, code, state):
        if key == Gdk.KEY_Escape:
            self.get_root().close()
            return True
        if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab) and not state & REQUIRED and not self.main_code:
            return False
        if not self.field.has_focus():
            if any(key in pair[2:] for pair in MODIFIERS):
                self.modifiers_outside.add(code)
                self._sensitivity()
            return bool(self.main_code or self.down)
        # Enter/Space in the field are consumed; they can never activate Apply.
        if key in ACTIVATE and not self.down:
            return True
        if key in (Gdk.KEY_Caps_Lock, Gdk.KEY_Num_Lock):
            return False
        if not self.session or not self.session.granted or getattr(self, "waiting", False):
            return True
        if code in self.down:
            return True
        if key in (Gdk.KEY_BackSpace, Gdk.KEY_Delete) and not self.down and not state & SUPPORTED:
            if self.edit.can_disable:
                self._disable()
            return True
        self.down[code] = key
        self._sensitivity()
        if self.main_code:
            self.edit.invalid(Reason.AMBIGUOUS, preserve=True)
            self._set(Verdict(Reason.AMBIGUOUS, warning=True))
            return True
        if any(key in pair[2:] for pair in MODIFIERS):
            self._display(held=self._held())
            return True
        self.main_code = code
        self.edit.invalid(Reason.RECORD)
        self.raw_draft = modifiers(state) + [Gtk.accelerator_get_label(key, MOD(0))]
        try:
            event = controller.get_current_event()
            if event.get_level() > 1 or Gdk.KEY_ISO_Level3_Shift in self.down.values():
                raise ShortcutError(LAYOUT)
            candidate = capture(self.get_display(), key, code, event.get_layout(), state)
        except (GLib.Error, TypeError, AttributeError):
            self.edit.invalid(LAYOUT)
            self._set(Verdict(LAYOUT, warning=True))
        except ShortcutError as error:
            self.edit.invalid(error.reason)
            self._set(Verdict(error.reason, warning=True, context=error.context))
        else:
            self.edit.replace(candidate)
            self.raw_draft = None
            verdict = self._check()
            self._set(Verdict(Reason.RELEASE) if not verdict.warning else verdict, announce=False)
        self._display()
        return True
