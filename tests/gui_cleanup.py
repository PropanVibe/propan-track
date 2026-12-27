"""Final close, reversible hiding and ownership on the disposable display."""

import threading
import unittest
from unittest.mock import patch
import weakref

from tests.native import native_controller, require_test_display, settle, until

require_test_display()
from propan_track.core.models import PlaybackState, TrackSnapshot
from propan_track.ui import dialogs
from propan_track.ui.window import MainWindow
from tests.gui_input import walk
from gi.repository import Adw, Gdk, Gio, Gtk


class Cleanup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = Adw.Application(application_id="dev.propan.Track.Cleanup",
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
        assert cls.app.register(None)

    def window(self):
        controller = native_controller()
        self.addCleanup(controller.shutdown)
        window = MainWindow(self.app, controller)
        controller.update("test", "Player", PlaybackState.PLAYING, TrackSnapshot("Track"))
        window.present()
        until(lambda: window.is_active() and window.visible_card() == controller.card)
        return window

    def test_about_icons(self):
        window = self.window()
        released = []
        icons = []

        def open_about():
            dialogs.about(window)
            dialog = window.secondary_window
            until(dialog.is_active)
            image = next(widget for widget in walk(dialog)
                         if isinstance(widget, Gtk.Image) and widget.get_pixel_size() == 96)
            icons.append(image.get_paintable().weak_ref(released.append, 1))
            dialog.close()
            until(window.is_active)

        for _ in range(3):
            open_about()
        settle()
        window.close()
        self.assertEqual(len(released), 3)

    def test_controller_shutdown(self):
        controller = native_controller()
        controller.start()
        stopped = weakref.ref(controller)
        controller.shutdown()
        del controller
        settle()
        self.assertIsNone(stopped())

    def test_release(self):
        marks = []

        def watch(obj, name):
            return weakref.ref(obj), obj.weak_ref(marks.append, name)

        def cycle():
            window = self.window()
            refs = [watch(obj, name) for name, obj in (
                ("window", window), ("root", window.get_content()), ("spread", window.spread),
                ("about", window.lookup_action("about")), ("player", window.player_action),
                ("label", window.spread.labels[1]), ("menu", window.menu.get_popover()))]
            window.close()
            return refs

        refs = cycle()
        settle(350)
        self.assertFalse(self.app.get_windows())
        self.assertEqual(len(marks), len(refs), marks)
        self.assertFalse(any(ref() is not None for ref, _ in refs))

    def test_destroy(self):
        window = self.window()
        window.destroy()
        self.assertTrue(window.cancel.is_cancelled())
        self.assertIsNone(window.event_hook)
        self.assertFalse(window.get_settings().handler_is_connected(window.scale_handler))

    def test_display(self):
        released = []
        providers = []
        add = Gtk.StyleContext.add_provider_for_display

        def register(display, provider, priority):
            providers.append(provider.weak_ref(released.append, 1))
            add(display, provider, priority)

        with patch.object(Gtk.StyleContext, "add_provider_for_display", register):
            window = self.window()
            window.set_visible(False)
            window.present()
            until(window.is_active)
            self.assertFalse(released)
            self.assertTrue(window.has_action("about"))
            window.close()
            del window
        settle()
        self.assertEqual(len(released), 1)

    def test_pending_close(self):
        window = self.window()
        window.output(window.shown, True)
        self.assertTrue(window.outputs.save)
        window.freeze("independent")
        window.close()
        self.assertTrue(window.outputs.closed and window.cancel.is_cancelled())
        self.assertFalse(window.saving)
        self.assertNotIn("save", window.locks)
        self.assertIn("independent", window.locks)

    def test_late_choice(self):
        window = self.window()
        choices = []

        def choose(dialog, parent, cancel, callback):
            choices.append(callback)

        with patch.object(Gtk.FileDialog, "save", choose):
            window.output(window.shown, True)
            until(lambda: choices)
            old = choices.pop()
            old(self, None)
            window.output(window.shown, True)
            until(lambda: choices)
            old(self, None)
            still_saving = window.saving and "save" in window.locks
            window.close()
            self.assertFalse(window.saving)
            choices.pop()(self, None)
            self.assertFalse(choices)
            self.assertTrue(still_saving)

    def save_finish(self, result):
        return None

    def test_encoder_exit(self):
        window = self.window()
        workers = []
        gate = threading.Event()
        original = Gdk.Texture.save_to_png_bytes

        def encode(texture):
            workers.append(threading.current_thread())
            gate.wait(4)
            return original(texture)

        with patch.object(Gdk.Texture, "save_to_png_bytes", encode):
            try:
                window.output(window.shown, False)
                until(lambda: workers)
                window.close()
            finally:
                gate.set()
            until(lambda: not workers[0].is_alive())
            self.assertFalse(workers[0].daemon)
            self.assertIsNone(window.outputs.encoder.last)
