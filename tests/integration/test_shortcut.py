"""Real GNOME schemas on check.sh's memory backend. No desktop changes."""

import os
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from propan_track.services import shortcut as s


@unittest.skipUnless(os.environ.get("GSETTINGS_BACKEND") == "memory", "needs isolated settings")
class Shortcuts(unittest.TestCase):
    @contextmanager
    def assertReason(self, reason):
        with self.assertRaises(s.ShortcutError) as error:
            yield
        self.assertEqual(error.exception.reason, reason)

    def setUp(self):
        if not all(map(s._schema, (*s.BUILTINS, s.MUTTER, s.CUSTOM, s.GLOBAL, s.APP))):
            self.skipTest("HELD GNOME schemas")
        self.enterContext(patch.dict(os.environ, XDG_CURRENT_DESKTOP="GNOME"))
        self.enterContext(patch.object(s, "_launcher", return_value=Path("/usr/bin/propan-track")))
        # No display in this suite. Give distinct symbols distinct positions.
        self.enterContext(patch.object(s, "_codes", side_effect=lambda key: {key}))
        self.adapter = a = s.Shortcut()
        self.extra = s.PATH.replace("propan-track/", "other/")
        self.other = a._item(self.extra)
        for item in (a.item, self.other):
            for field in s.FIELDS:
                self.addCleanup(item.reset, field)
        self.addCleanup(a.media.reset, s.LIST)
        self.other.set_string("command", "other")
        self.other.set_string("binding", "<Super><Shift>m")
        a.media.set_strv(s.LIST, [self.extra])

    def test_registration_must_leave_list_readable(self):
        a = self.adapter
        for paths in ([f"/p{i}/" for i in range(256)], ["/" + "x"*65500 + "/"]):
            self.assertTrue(a.media.set_strv(s.LIST, paths))
            with self.assertReason(s.INCOMPLETE):
                a.change(a.read(), "<Control><Alt>k")
            self.assertEqual(a.media.get_strv(s.LIST), paths)
            self.assertEqual(a._values(), ("", "", ""))
            self.assertFalse(a.read().listed)

    def test_change_conflict_and_disable(self):
        a = self.adapter
        start = a.read()
        self.assertEqual(start, s.Status())
        self.assertTrue(a.conflict("<Alt>F4"))
        with self.assertReason(s.CONFLICT):
            a.change(start, "<Shift><Super>M")
        # Headless tests have no keymap. Supply the observed RU/US keycode.
        self.other.set_string("binding", "<Shift><Super>Cyrillic_softsign")
        with patch.object(s, "_codes", return_value={58}), self.assertReason(s.CONFLICT):
            a.change(start, "<Shift><Super>M")
        self.other.set_string("binding", "<Super><Shift>m")
        for value in ("<Control><Alt>j", "<Control><Alt>j", "<Control><Alt>k"):
            a.change(a.read(), value)
            self.assertEqual(a.media.get_strv(s.LIST), [self.extra, s.PATH])
            self.assertEqual(s.Shortcut().read().binding, value)
        a.change(a.read(), "")
        self.assertEqual(a.media.get_strv(s.LIST), [self.extra])
        self.assertEqual(a._values(), ("", "", ""))
        self.assertEqual(self.other.get_string("binding"), "<Super><Shift>m")

    def test_same_record_across_languages(self):
        a = self.adapter
        a.change(a.read(), "<Control><Alt>j")
        for language in ("de_DE", "es_MX", "fr_CA", "en_GB", "ru_RU"):
            with patch.dict(os.environ, LANGUAGE=language):
                fresh = s.Shortcut()
                status = fresh.read()
                self.assertTrue(status.listed)
                self.assertIsNone(status.problem)
                self.assertEqual(fresh._values(), ("Propan Track", "gtk-launch dev.propan.Track", status.binding))
                fresh.change(status, "<Control><Alt>k")
                self.assertEqual(a.media.get_strv(s.LIST), [self.extra, s.PATH])
        a.change(a.read(), "")
        self.assertEqual(a.media.get_strv(s.LIST), [self.extra])

    def test_repurposed_and_external(self):
        a = self.adapter
        before = a.read()
        a.item.set_string("name", "orphan")
        with self.assertRaises(s.ShortcutError):
            a.change(before, "<Control><Alt>k")
        a.item.reset("name")
        self.other.set_string("command", "/usr/bin/gtk-launch dev.propan.Track.desktop")
        self.assertTrue(a.read().problem)
        self.assertEqual(a.read().binding, "<Super><Shift>m")
        self.other.set_string("command", "other")
        a.change(before, "<Control><Alt>k")
        owned = a.read()
        a.item.set_string("command", "repurposed")
        with self.assertRaises(s.ShortcutError):
            a.change(owned, "")
        self.assertEqual(a.item.get_string("command"), "repurposed")
        self.assertIn(s.PATH, a.media.get_strv(s.LIST))

    def test_failed_registration_preserves_concurrent_addition(self):
        a = self.adapter
        write = a.media.set_strv

        def fail(*_):
            write(s.LIST, [self.extra, "/new/"])
            return False

        with patch.object(a.media, "set_strv", fail), self.assertRaises(s.ShortcutError):
            a.change(a.read(), "<Control><Alt>j")
        self.assertEqual(a.media.get_strv(s.LIST), [self.extra, "/new/"])
        self.assertEqual(a._values(), ("", "", ""))

    def test_unavailable(self):
        with patch.object(s, "_schema", return_value=None), self.assertRaises(s.ShortcutError):
            s.Shortcut()
        with patch.object(s, "_launcher", side_effect=s.ShortcutError(s.UNAVAILABLE)):
            self.assertEqual(self.adapter.read().problem, s.UNAVAILABLE)
        with patch.object(self.adapter.item, "is_writable", return_value=False):
            self.assertTrue(self.adapter.read().problem)
            with self.assertRaises(s.ShortcutError):
                self.adapter.change(s.Status(), "<Control><Alt>j")

    def test_stale_and_duplicate_entries(self):
        a = self.adapter
        a.change(a.read(), "<Ctrl><Alt>j")
        stale = a.read()
        self.assertEqual(stale.binding, "<Control><Alt>j")
        a.item.set_string("binding", "<Control><Alt>k")
        with self.assertReason(s.CHANGED):
            a.change(stale, "")
        self.assertEqual(s.Shortcut().read().binding, "<Control><Alt>k")
        a.media.set_strv(s.LIST, [self.extra, s.PATH, s.PATH])
        self.assertTrue(a.read().problem)
        with self.assertRaises(s.ShortcutError):
            a.change(stale, "<Alt>F9")
        self.assertEqual(a.media.get_strv(s.LIST), [self.extra, s.PATH, s.PATH])

    def test_invalid_and_reserved_never_reach_backend(self):
        a = self.adapter
        for value in ("q", "<Shift>m", "<Super>Left", "<Alt>F13", "<Ctrl>Q",
                      "<Alt>F4", "<Control><Alt>F3", "<Control>Greek_alpha", "<Ctrl>c", "<Ctrl>v"):
            with self.subTest(value=value), self.assertRaises(s.ShortcutError):
                a.change(a.read(), value)
        self.assertEqual(a._values(), ("", "", ""))
        self.assertEqual(a.media.get_strv(s.LIST), [self.extra])

    def test_failed_fresh_readback_restores_previous(self):
        a = self.adapter
        a.change(a.read(), "<Control><Alt>j")
        previous = a.read()
        verify = a._verify
        for value in ("<Control><Alt>k", ""):
            def fail_once(*args):
                verify(*args)
                a.media.set_strv(s.LIST, a.media.get_strv(s.LIST) + ["/added/"])
                a._verify = verify
                raise s.GLib.Error("private failure")

            with patch.object(a, "_verify", fail_once), self.assertReason(s.FAILED):
                a.change(previous, value)
            self.assertEqual(s.Shortcut().read(), previous)
            self.assertCountEqual(a.media.get_strv(s.LIST), [self.extra, s.PATH, "/added/"])
            a.media.set_strv(s.LIST, [self.extra, s.PATH])

    def test_external_repurpose_during_write_is_not_rolled_back(self):
        a = self.adapter
        a.change(a.read(), "<Control><Alt>j")

        def replace(*args):
            a.item.set_string("command", "external")

        with patch.object(a, "_write", replace), self.assertReason(s.UNCERTAIN):
            a.change(a.read(), "<Control><Alt>k")
        self.assertEqual(a.item.get_string("command"), "external")
        self.assertEqual(a.media.get_strv(s.LIST), [self.extra, s.PATH])

    def test_successful_setter_without_membership_is_not_success(self):
        a = self.adapter
        with patch.object(a.media, "set_strv", return_value=True), self.assertRaises(s.ShortcutError):
            a.change(a.read(), "<Control><Alt>j")
        self.assertEqual(s.Shortcut().read(), s.Status())

    def test_non_gnome_and_locked_registration(self):
        with patch.dict(os.environ, XDG_CURRENT_DESKTOP="other"), self.assertRaises(s.ShortcutError):
            s.Shortcut()
        a = self.adapter
        if a.schema.has_key("enable-in-lockscreen"):
            self.addCleanup(a.item.reset, "enable-in-lockscreen")
            a.item.set_boolean("enable-in-lockscreen", True)
            self.assertTrue(a.read().problem)
            with self.assertRaises(s.ShortcutError):
                a.change(s.Status(), "<Alt>F9")
            self.assertTrue(a.item.get_boolean("enable-in-lockscreen"))

    def test_global_application_store_and_revocation(self):
        a = self.adapter
        registry = s.Gio.Settings.new(s.GLOBAL)
        app = s.Gio.Settings.new_with_path(s.APP, registry.props.path + "dev.propan.Test/")
        self.addCleanup(registry.reset, "applications")
        self.addCleanup(app.reset, "shortcuts")
        registry.set_strv("applications", ["dev.propan.Test"])

        def store(props):
            app.set_value("shortcuts", s.GLib.Variant("a(sa{sv})", [("test", props)]))

        chord = "<Control><Alt>j"
        store({"shortcuts": s.GLib.Variant("as", ["disabled", "<Mod1><Primary>J"])})
        self.assertEqual(a.conflict(chord), s.Conflict(chord, s.APP, "dev.propan.Test"))
        with self.assertReason(s.CONFLICT):
            a.change(a.read(), chord)
        store({"shortcuts": s.GLib.Variant("s", "CTRL+ALT+j")})
        with self.assertReason(s.INCOMPLETE):
            a.change(a.read(), chord)
        self.assertEqual(a._values(), ("", "", ""))
        store({"description": s.GLib.Variant("s", "disabled")})
        self.assertIsNone(a.conflict(chord))

    def test_physical_equivalence_and_missing_map(self):
        chord = "<Shift><Control>3"
        for alias in ("numbersign", "numerosign", "0x0c"):
            self.other.set_string("binding", "<Ctrl><Shft>" + alias)
            with patch.object(s, "_codes", return_value={12}):
                self.assertEqual(self.adapter.conflict(chord).source, s.CUSTOM)
            with patch.object(s, "_codes", return_value=set()), self.assertReason(s.INCOMPLETE):
                self.adapter.conflict(chord)

    def test_unknown_mapping_and_plain_owners(self):
        for codes in (set(), {38, 44}):
            with patch.object(s, "_codes", return_value=codes), self.assertReason(s.INCOMPLETE):
                self.adapter.conflict("<Control><Alt>j")
        chord = "<Shift><Super>m"
        self.assertEqual(self.adapter.conflict(chord).owner, "Другое пользовательское сочетание")
        self.other.set_string("name", "<b>Test\n\u202e" + "a"*300)
        owner = self.adapter.conflict(chord).owner
        self.assertLessEqual(len(owner), 80)
        self.assertTrue(owner.isprintable() and "<" not in owner)

    def test_remove_without_launcher_only_if_owned(self):
        a = self.adapter
        a.change(a.read(), "<Control><Alt>j")
        with patch.object(s, "_launcher", side_effect=s.ShortcutError(s.UNAVAILABLE)):
            saved = a.read()
            self.assertTrue(saved.problem and saved.listed)
            with self.assertRaises(s.ShortcutError):
                a.change(saved, "<Control><Alt>k")
            a.change(saved, "")
            self.assertEqual(a._paths(), [self.extra])
            self.assertEqual(a._values(), ("", "", ""))

    def test_reorder_and_failed_rollback(self):
        a = self.adapter
        a.media.set_strv(s.LIST, ["/more/", self.extra])
        a.change(a.read(), "<Control><Alt>j")
        previous = a.read()
        write = a._write

        def reorder(values):
            write(values)
            a.media.set_strv(s.LIST, [self.extra, "/more/", s.PATH])

        with patch.object(a, "_write", reorder), self.assertReason(s.FAILED):
            a.change(previous, "<Control><Alt>k")
        self.assertEqual(a._paths(), [self.extra, "/more/", s.PATH])
        self.assertEqual(a.read(), previous)
        with patch.object(s.Shortcut, "_verify", side_effect=OSError), self.assertReason(s.UNCERTAIN):
            a.change(previous, "<Control><Alt>k")
        self.assertEqual(a.read(), previous)

    def test_declared_extension_fields_only(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(s, "DEFINITIONS", Path(folder)):
            definition = Path(folder, "fixture.xml")
            definition.write_text('<KeyListEntries schema="org.gnome.shell.extensions.test">'
                                  '<KeyListEntry name="shortcut"/>'
                                  '<KeyListEntry schema="other" name="private"/>'
                                  '</KeyListEntries>')
            self.assertEqual(s._extensions(), {"org.gnome.shell.extensions.test": {"shortcut"}})
            with self.assertReason(s.INCOMPLETE):
                self.adapter.change(s.Status(), "<Ctrl><Alt>j")

    def test_static_scalar_and_scan_limits(self):
        a = self.adapter
        chord = "<Control><Alt>k"
        self.addCleanup(a.media.reset, "calculator-static")
        a.media.set_strv("calculator-static", [chord])
        self.assertEqual(a.conflict(chord).source, s.MEDIA)
        a.media.reset("calculator-static")
        mutter = s.Gio.Settings.new(s.MUTTER)
        self.addCleanup(mutter.reset, "overlay-key")
        mutter.set_string("overlay-key", chord)
        self.assertEqual(a.conflict(chord).source, s.MUTTER)
        a.media.set_strv(s.LIST, [self.extra] * 257)
        with self.assertReason(s.INCOMPLETE):
            a.change(s.Status(), chord)

    def test_sources_required_and_read_failure(self):
        a = self.adapter
        lookup = s._schema
        for missing in (*s.BUILTINS, s.MUTTER, s.GLOBAL, s.APP):
            with patch.object(s, "_schema", lambda name: None if name == missing else lookup(name)), \
                    self.assertReason(s.INCOMPLETE):
                a.change(s.Status(), "<Control><Alt>k")
        with patch.object(a.media, "get_value", side_effect=PermissionError), self.assertReason(s.INCOMPLETE):
            a.change(s.Status(), "<Control><Alt>k")
        self.assertEqual(a._values(), ("", "", ""))

    def test_stale_preview_and_late_conflict(self):
        a = self.adapter
        chord = "<Control><Alt>k"
        a.change(a.read(), "<Control><Alt>j")
        before = a.read()
        self.assertIsNone(a.conflict(chord))
        self.other.set_string("binding", chord)
        with self.assertReason(s.CONFLICT):
            a.change(before, chord)
        self.other.reset("binding")
        write = a._write

        def occupy(values):
            write(values)
            self.other.set_string("binding", chord)

        with patch.object(a, "_write", occupy), self.assertReason(s.CONFLICT):
            a.change(before, chord)
        self.assertEqual(a.read(), before)
        self.assertEqual(self.other.get_string("binding"), chord)

    def test_concurrent_removal_and_lock(self):
        a = self.adapter
        write = a._write
        a.change(a.read(), "<Control><Alt>j")
        before = a.read()

        def remove(values):
            write(values)
            a.media.set_strv(s.LIST, [s.PATH])

        with patch.object(a, "_write", remove), self.assertReason(s.FAILED):
            a.change(before, "<Control><Alt>k")
        self.assertEqual(a.media.get_strv(s.LIST), [s.PATH])
        self.assertEqual(a.read(), before)

        def lock(values):
            write(values)
            a.item.set_boolean(s.LOCK, True)

        self.addCleanup(a.item.reset, s.LOCK)
        with patch.object(a, "_write", lock), self.assertReason(s.UNCERTAIN):
            a.change(before, "<Control><Alt>k")
        self.assertTrue(a.item.get_boolean(s.LOCK))
        self.assertEqual(a._values()[2], "<Control><Alt>k")


class LauncherValidation(unittest.TestCase):
    def test_reject_missing_or_unrelated_launcher(self):
        with patch.object(s.Gio.DesktopAppInfo, "new") as lookup, \
                patch.object(s.Gio.DesktopAppInfo, "new_from_filename") as direct:
            entry = direct.return_value = lookup.return_value
            entry.get_id.return_value = s.APP_ID + ".desktop"
            entry.get_boolean.return_value = False
            entry.should_show.return_value = True
            entry.get_commandline.return_value = "propan-track"
            with patch.object(s.shutil, "which", return_value=None), self.assertRaises(s.ShortcutError):
                s._launcher()
            with patch.object(s.shutil, "which", side_effect=lambda name: "/usr/bin/" + name):
                self.assertEqual(s._launcher(), Path("/usr/bin/propan-track"))
                entry.get_boolean.return_value = True
                with self.assertRaises(s.ShortcutError):
                    s._launcher()
                entry.get_boolean.return_value = False
            entry.get_commandline.return_value = "/usr/bin/true"
            with self.assertRaises(s.ShortcutError):
                s._launcher()
            lookup.return_value = None
            with self.assertRaises(s.ShortcutError):
                s._launcher()
