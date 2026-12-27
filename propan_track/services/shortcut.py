"""One GNOME custom launcher. No registration at startup or on inspection."""

from functools import cache, wraps
import gettext
import os
from pathlib import Path
import re
import shlex
import shutil
from xml.etree import ElementTree

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk

from propan_track.localization import _
from propan_track import APP_ID, APP_NAME
from propan_track.rules.shortcut import Conflict, Reason, ShortcutError, Status

MEDIA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM = MEDIA + ".custom-keybinding"
LIST = "custom-keybindings"
PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/propan-track/"
COMMAND = "gtk-launch " + APP_ID
FIELDS = ("name", "command", "binding")
LOCK = "enable-in-lockscreen"
GLOBAL = "org.gnome.settings-daemon.global-shortcuts"
APP = GLOBAL + ".application"
MUTTER = "org.gnome.mutter"
BUILTINS = (MEDIA, "org.gnome.desktop.wm.keybindings", "org.gnome.shell.keybindings",
            "org.gnome.mutter.keybindings", "org.gnome.mutter.wayland.keybindings")
DEFINITIONS = Path("/usr/share/gnome-control-center/keybindings")
DOMAINS = dict(zip(BUILTINS, ("gnome-settings-daemon", "gsettings-desktop-schemas",
                              "gnome-shell", "mutter", "mutter")))
UNAVAILABLE, CHANGED, CONFLICT, INCOMPLETE, LAYOUT, FAILED, UNCERTAIN, RESERVED, INVALID = (
    Reason.UNAVAILABLE, Reason.CHANGED, Reason.CONFLICT, Reason.INCOMPLETE, Reason.LAYOUT,
    Reason.FAILED, Reason.UNCERTAIN, Reason.RESERVED, Reason.INVALID)
MOD = Gdk.ModifierType
REQUIRED = MOD.SUPER_MASK | MOD.CONTROL_MASK | MOD.ALT_MASK
SUPPORTED = REQUIRED | MOD.SHIFT_MASK


def _errors(reason):
    def decorate(method):
        @wraps(method)
        def call(*args, **kwargs):
            try:
                return method(*args, **kwargs)
            except (GLib.Error, OSError):
                raise ShortcutError(reason) from None
        return call
    return decorate


def _args(command):
    try:
        return shlex.split(command)
    except ValueError:
        return []


def _launcher():
    try:
        entry = Gio.DesktopAppInfo.new(APP_ID + ".desktop")
        if entry:
            direct = Gio.DesktopAppInfo.new_from_filename(entry.get_filename())
            if (entry.get_id() != APP_ID + ".desktop" or not direct or
                    entry.get_string("Exec") != direct.get_string("Exec") or
                    entry.get_boolean("DBusActivatable") or direct.get_boolean("DBusActivatable")):
                entry = None
    except TypeError:
        entry = None
    args = _args(entry.get_commandline() or "") if entry and entry.should_show() else []
    if args[:1] == ["/usr/bin/env"]:
        args = args[1:]
    if len(args) == 1 and shutil.which("gtk-launch"):
        target = shutil.which(args[0].replace("%%", "%"))
        if target:
            path = Path(target).resolve()
            if path == Path("/usr/bin/propan-track"):
                return path
            root = path.parent.parent
            if (path == root / "scripts/run.sh" and (root / "propan_track/__main__.py").is_file()
                    and (root / "data" / (APP_ID + ".svg")).is_file()
                    and (root / ".git/HEAD").read_text().strip() == "ref: refs/heads/main"
                    and not root.is_relative_to(Path.home() / ".codex/worktrees")
                    and (not root.is_relative_to("/tmp") or root.is_relative_to(Path.home()))):
                return path
    raise ShortcutError(Reason.LAUNCHER)


def _matches(command, launcher):
    args = _args(command)
    if args[:1] == ["/usr/bin/env"]:
        args = args[1:]
    if len(args) == 2 and args[0] in ("gtk-launch", "/usr/bin/gtk-launch"):
        return args[1] in (APP_ID, APP_ID + ".desktop")
    root = Path(__file__).resolve().parents[2]
    targets = {"propan-track", "/usr/bin/propan-track", str(launcher),
               str(root / "Launch"), str(root / "scripts/run.sh")}
    if launcher.name == "run.sh":
        targets.add(str(launcher.parent.parent / "Launch"))
    return len(args) == 1 and args[0] in targets


def normalize(accel):
    ok, key, mods = Gtk.accelerator_parse(accel)
    return Gtk.accelerator_name(key, mods) if ok else ""


def validate(binding):
    binding = normalize(binding)
    ok, key, mods = Gtk.accelerator_parse(binding)
    if (not ok or not mods & REQUIRED or int(mods) & ~int(SUPPORTED)
            or not (Gdk.KEY_a <= key <= Gdk.KEY_z or Gdk.KEY_0 <= key <= Gdk.KEY_9
                    or Gdk.KEY_F1 <= key <= Gdk.KEY_F12)):
        raise ShortcutError(INVALID)
    if ((mods == MOD.CONTROL_MASK and chr(key) in "acvxz")
            or binding in ("<Control>q", "<Control>w", "<Alt>F4", "<Control>F4")
            or (Gdk.KEY_F1 <= key <= Gdk.KEY_F12
                and mods & MOD.CONTROL_MASK and mods & MOD.ALT_MASK)):
        raise ShortcutError(RESERVED)


def _schema(name):
    source = Gio.SettingsSchemaSource.get_default()
    return source.lookup(name, True) if source else None


def _required(name, fields=None, relocatable=False):
    schema = _schema(name)
    if not schema or bool(schema.get_path()) == relocatable:
        raise ShortcutError(INCOMPLETE)
    for field, kind in (fields or {}).items():
        if not schema.has_key(field) or schema.get_key(field).get_value_type().dup_string() != kind:
            raise ShortcutError(INCOMPLETE)
    return schema


def _check_size(value, limit=256):
    if value.get_size() > 65536 or value.n_children() > limit:
        raise ShortcutError(INCOMPLETE)


def _bounded(settings, key):
    value = settings.get_value(key)
    _check_size(value)
    return value.unpack()


def _title(text):
    return " ".join("".join(c if c.isprintable() and c not in "<>" else " "
                            for c in text[:256]).split())[:80]


def _app_name(app_id):
    try:
        app = Gio.DesktopAppInfo.new(app_id + ".desktop")
        if app and (name := _title(app.get_display_name())):
            return name
    except (TypeError, GLib.Error):
        pass
    return _title(app_id)


def _extensions():
    return _extension_fields(DEFINITIONS)


@cache
def _extension_fields(directory):
    # Only system-installed Keyboard panel declarations. Never enumerate preferences
    # or execute extension code. A declaration does not prove an active grab.
    fields = {}
    for index, path in enumerate(directory.glob("*.xml")):
        if index >= 64 or path.stat().st_size > 65536:
            raise ShortcutError(INCOMPLETE)
        try:
            root = ElementTree.parse(path).getroot()
        except ElementTree.ParseError:
            raise ShortcutError(INCOMPLETE) from None
        for entry in root.findall("KeyListEntry"):
            schema = entry.get("schema", root.get("schema", ""))
            if schema.startswith("org.gnome.shell.extensions."):
                fields.setdefault(schema, set()).add(entry.get("name", ""))
    return fields


def _action(source, field):
    if source.startswith("org.gnome.shell.extensions."):
        return _("In the GNOME extension settings")
    if field == "toggle-application-view":
        return _("GNOME — Show Applications")
    text = _required(source).get_key(field).get_summary() or ""
    catalog = gettext.translation(DOMAINS.get(source, "mutter"), fallback=True)
    title = catalog.gettext(text) if text else ""
    return _("GNOME — {action}").format(action=_title(title)) if title else _("GNOME Settings")


def _codes(key):
    display = Gdk.Display.get_default()
    if not display:
        return set()
    ok, entries = display.map_keyval(key)
    if not ok:
        return set()
    # Mutter resolves the first level containing the symbol per layout.
    levels = {}
    for entry in entries:
        levels[entry.group] = min(entry.level, levels.get(entry.group, entry.level))
    return {e.keycode for e in entries if e.level == levels[e.group]}


def _matches_key(value, key, mods, codes):
    if not value or value == "disabled":
        return False
    if len(value) > 256:
        raise ShortcutError(INCOMPLETE)
    # Mutter accepts Mod1/4 and hexadecimal hardware codes as well as GTK names.
    value = re.sub(r"(?i)<mod1>", "<Alt>", value)
    value = re.sub(r"(?i)<mod4>", "<Super>", value)
    value = re.sub(r"(?i)f([0-9]+)$", r"F\1", value)
    prefix, _, symbol = value.rpartition(">")
    hardware = re.fullmatch(r"0x[0-9a-fA-F]+", symbol)
    if hardware:
        value = prefix + ">a" if prefix else "a"
    ok, other, mask = Gtk.accelerator_parse(value)
    if not ok:
        if symbol.startswith("XF86") or symbol in ("Above_Tab", "Super", "Control"):
            return False
        raise ShortcutError(INCOMPLETE)
    if mask & (MOD.META_MASK | MOD.HYPER_MASK):
        raise ShortcutError(INCOMPLETE)
    if mask != mods:
        return False
    if hardware:
        if not codes:
            raise ShortcutError(INCOMPLETE)
        return int(symbol, 16) in codes
    if other == key:
        return True
    mapped = _codes(other)
    if mapped & codes:
        return True
    if (not mapped or not codes) and (Gdk.keyval_to_unicode(other) > 127 or symbol == "numbersign"):
        raise ShortcutError(INCOMPLETE)
    return False


class Shortcut:
    validate = staticmethod(validate)
    normalize = staticmethod(normalize)

    def __init__(self):
        if "GNOME" not in os.getenv("XDG_CURRENT_DESKTOP", "").upper().split(":"):
            raise ShortcutError(Reason.GNOME_ONLY)
        media = _required(MEDIA, {LIST: "as"})
        self.schema = _required(CUSTOM, {**dict.fromkeys(FIELDS, "s"), LOCK: "b"}, True)
        self.media = Gio.Settings.new_full(media, None, None)
        self.item = self._item(PATH)

    def _item(self, path):
        return Gio.Settings.new_full(self.schema, None, path)

    def _values(self):
        return tuple(self.item.get_string(k) for k in FIELDS)

    def _paths(self):
        paths = _bounded(self.media, LIST)
        if any(not p.startswith("/") or not p.endswith("/") or "//" in p for p in paths):
            raise ShortcutError(INCOMPLETE)
        return paths

    def _others(self):
        for path in self._paths():
            if path != PATH:
                yield self._item(path)

    def _writable(self):
        return self.media.is_writable(LIST) and all(self.item.is_writable(k) for k in FIELDS)

    @_errors(INCOMPLETE)
    def read(self, watch=None):
        if watch:
            watch(self.item)
            watch(self.media)
        name, command, binding = self._values()
        count = self._paths().count(PATH)
        registered = bool(count)
        if self.item.get_boolean(LOCK) or count > 1 or (registered and
                (name, command) != (APP_NAME, COMMAND)) or (not registered and any((name, command, binding))):
            return Status(binding if registered and _matches(command, Path("/usr/bin/propan-track")) else "",
                          Reason.OWNERSHIP)
        problem = None
        try:
            launcher = _launcher()
        except (OSError, RuntimeError, ShortcutError, GLib.Error) as error:
            # A missing launcher blocks creation, but not removal of a verified record.
            problem = error.reason if isinstance(error, ShortcutError) else UNAVAILABLE
            launcher = Path("/usr/bin/propan-track")
        for other in self._others():
            if watch:
                watch(other)
            if _matches(other.get_string("command"), launcher):
                return Status(other.get_string("binding"), Reason.EXTERNAL)
        if not self._writable():
            return Status(binding, Reason.WRITE_LOCKED, registered)
        return Status(binding, problem, registered)

    def _bindings(self, watch):
        for item in self._others():
            if watch:
                watch(item)
            name = _title(item.get_string("name")) or _("Another custom shortcut")
            yield CUSTOM, name, item.get_string("binding")
        groups = dict.fromkeys(BUILTINS)
        groups[MUTTER] = ("overlay-key", "locate-pointer-key")
        groups.update(_extensions())
        for name, fields in groups.items():
            schema = _required(name)
            settings = Gio.Settings.new_full(schema, None, None)
            if watch:
                watch(settings)
            for field in fields or schema.list_keys():
                if name == MEDIA and field in (LIST, "volume-step"):
                    continue
                if not schema.has_key(field):
                    raise ShortcutError(INCOMPLETE)
                info = schema.get_key(field)
                kind = info.get_value_type().dup_string()
                if kind == "as":
                    values = _bounded(settings, field)
                elif kind == "s":
                    values = [settings.get_string(field)]
                else:
                    raise ShortcutError(INCOMPLETE)
                for value in values:
                    yield name, field, value

        # GNOME 48 stores assigned GTK accelerators, not portal preferred_trigger strings.
        registry = Gio.Settings.new_full(_required(GLOBAL, {"applications": "as"}), None, None)
        schema = _required(APP, {"shortcuts": "a(sa{sv})"}, True)
        if watch:
            watch(registry)
        for app_id in _bounded(registry, "applications"):
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,255}", app_id):
                raise ShortcutError(INCOMPLETE)
            settings = Gio.Settings.new_full(schema, None, registry.props.path + app_id + "/")
            if watch:
                watch(settings)
            for shortcut_id, props in _bounded(settings, "shortcuts"):
                values = props.get("shortcuts", [])
                if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                    raise ShortcutError(INCOMPLETE)
                for value in values:
                    yield APP, app_id, value

    def conflict(self, binding, watch=None):
        status = self.read()
        if status.problem:
            raise ShortcutError(status.problem)
        return self.scan(binding, watch)

    @_errors(INCOMPLETE)
    def scan(self, binding, watch):
        """Check configured bindings after the caller has read ownership."""
        binding = normalize(binding)
        ok, key, mods = Gtk.accelerator_parse(binding)
        if not ok or not key:
            raise ShortcutError(INVALID)
        codes = _codes(key)
        if len(codes) != 1:
            raise ShortcutError(INCOMPLETE)
        for index, (source, owner, value) in enumerate(self._bindings(watch)):
            if index >= 4096:
                raise ShortcutError(INCOMPLETE)
            if _matches_key(value, key, mods, codes):
                if source == APP:
                    owner = _app_name(owner)
                elif source != CUSTOM:
                    owner = _action(source, owner)
                return Conflict(binding, source, owner)
        return None

    def check(self, binding, watch=None):
        validate(binding)
        conflict = self.conflict(binding, watch)
        if conflict:
            raise ShortcutError(CONFLICT, conflict.owner)

    def _write(self, values):
        # Stage the relocatable keys as one changeset, never a half-built command.
        staged = self._item(PATH)
        staged.delay()
        for key, value in zip(FIELDS, values):
            if not value:
                staged.reset(key)
            elif not staged.set_string(key, value):
                staged.revert()
                raise ShortcutError(FAILED)
        staged.apply()
        Gio.Settings.sync()
        if self._values() != values:
            raise ShortcutError(FAILED)

    def _guard(self, values, listed):
        paths = self._paths()
        if (self._values() != values or paths.count(PATH) != int(listed)
                or self.item.get_boolean(LOCK) or not self._writable()):
            raise ShortcutError(CHANGED)
        return paths

    def _register(self, enable, values):
        # Merge with the latest list. GSettings has no inter-process compare-and-swap.
        paths = self._guard(values, not enable)
        updated = paths + [PATH] if enable else [p for p in paths if p != PATH]
        _check_size(GLib.Variant("as", updated))
        if self._guard(values, not enable) != paths:
            raise ShortcutError(CHANGED)
        if not self.media.set_strv(LIST, updated):
            raise ShortcutError(FAILED)
        Gio.Settings.sync()
        if self._guard(values, enable) != updated:
            raise ShortcutError(FAILED)

    @staticmethod
    def _verify(values, listed, foreign, check=True):
        fresh = Shortcut()
        if check and listed:
            fresh.check(values[2])
        paths = fresh._guard(values, listed)
        if [p for p in paths if p != PATH] != foreign:
            raise ShortcutError(FAILED)

    def _rollback(self, old, new, listed):
        fresh = Shortcut()
        values = fresh._values()
        paths = fresh._paths()
        count = paths.count(PATH)
        if (values not in (old, new) or count > 1 or (listed and any(new) and not count)
                or (count and not any(values))):
            raise ShortcutError(UNCERTAIN)
        fresh._guard(values, count)
        if not listed and count and values == new:
            fresh._register(False, new)
            count = 0
        if values == new and new != old:
            fresh._guard(new, count)
            fresh._write(old)
        if listed and not count and not any(new):
            fresh._register(True, old)
        fresh._verify(old, listed, [p for p in paths if p != PATH], False)

    @_errors(FAILED)
    def change(self, previous, binding):
        current = self.read()
        if current != previous or (current.problem and (binding or not current.listed)):
            raise ShortcutError(current.problem or CHANGED)
        if binding:
            binding = normalize(binding)
            self.check(binding)
        listed = current.listed
        old = (APP_NAME, COMMAND, current.binding) if listed else ("", "", "")
        new = (APP_NAME, COMMAND, binding) if binding else ("", "", "")
        if self.read() != current:
            raise ShortcutError(CHANGED)
        paths = self._guard(old, listed)
        foreign = [p for p in paths if p != PATH]
        # Never commit a list too large to verify or roll back.
        if binding and not listed:
            _check_size(GLib.Variant("as", paths + [PATH]))
        if old == new:
            return
        try:
            if not binding:
                self._register(False, old)
            self._guard(old, listed and bool(binding))
            self._write(new)
            if binding and not listed:
                self._register(True, new)
            self._verify(new, bool(binding), foreign)
        except (ShortcutError, GLib.Error, OSError) as error:
            try:
                self._rollback(old, new, listed)
            except (ShortcutError, GLib.Error, OSError):
                raise ShortcutError(UNCERTAIN) from None
            if isinstance(error, ShortcutError) and error.reason in (CONFLICT, INCOMPLETE):
                raise
            raise ShortcutError(FAILED) from None
