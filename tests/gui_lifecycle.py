"""Launch the real application on a disposable bus with a native display."""

from pathlib import Path
import subprocess
import unittest

from gi.repository import Gio, GLib

from propan_track import APP_ID, __version__
from tests.native import require_test_display, until


class Lifecycle(unittest.TestCase):
    def test_activation_quit_reopen(self):
        require_test_display()
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        root = Path(__file__).resolve().parents[1]
        launch = root / "Launch"
        diagnostic = subprocess.check_output([launch, "--diagnose-launch"], text=True)
        self.assertIn(f"{APP_ID} {__version__} mode=source", diagnostic)
        self.assertIn(f"module={root}/propan_track/__init__.py", diagnostic)

        def owner():
            return bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                 "org.freedesktop.DBus", "GetConnectionUnixProcessID",
                                 GLib.Variant("(s)", (APP_ID,)), None, 0, 2000, None).unpack()[0]

        for _ in range(2):
            with subprocess.Popen([launch]) as process:
                try:
                    actions = Gio.DBusActionGroup.get(bus, APP_ID, "/" + APP_ID.replace(".", "/"))
                    until(lambda: actions.has_action("quit"), timeout=6)
                    self.assertEqual(owner(), process.pid)
                    subprocess.run([launch], check=True, timeout=5)
                    self.assertEqual(owner(), process.pid)
                    actions.activate_action("quit", None)
                    self.assertEqual(process.wait(5), 0)
                finally:
                    if process.poll() is None:
                        process.kill()
