"""Adw.Application entry point for Propan Track."""

from __future__ import annotations

import logging
from pathlib import Path
import sys
from typing import Optional
import weakref

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from propan_track import APP_ID, APP_NAME
from propan_track.application import ApplicationController
from propan_track.services.artwork import ArtworkService
from propan_track.services.mpris import MprisService
from propan_track.ui.window import MainWindow


def create_controller():
    # Discovery starts explicitly after assembly; callbacks cannot run before
    # the controller has received both already constructed native adapters.
    def updated(*args):
        if (target := owner()) is not None:
            target.update(*args)

    def removed(source_id):
        if (target := owner()) is not None:
            target.remove(source_id)

    media = MprisService(on_source_updated=updated, on_source_removed=removed)
    controller = ApplicationController(ArtworkService(), media)
    # The controller owns discovery. Its callbacks must not own it back.
    owner = weakref.ref(controller)
    return controller


class PropanTrackApplication(Adw.Application):
    """Single-instance libadwaita application."""

    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self._controller: Optional[ApplicationController] = None
        self._window: Optional[MainWindow] = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)

        display = Gdk.Display.get_default()
        if display is not None:
            data_dir = Path(__file__).resolve().parent.parent.parent / "data"
            if data_dir.is_dir():
                Gtk.IconTheme.get_for_display(display).add_search_path(str(data_dir))

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", self._quit)
        self.add_action(quit_action)

        self.set_accels_for_action("app.quit", ["<Control>q"])

        self._controller = create_controller()

    def do_activate(self) -> None:
        initial = self._window is None
        if initial:
            assert self._controller is not None
            self._window = MainWindow(self, self._controller)
        # Idempotent, also recover on reactivation after discovery failed.
        if self._controller.start() and initial:
            # Preserve Enter for an existing player only during cold start.
            self._window.startup_focus_until = GLib.get_monotonic_time() + 1_000_000
        (self._window.secondary_window or self._window).present()

    def _quit(self, *_):
        if self._window is not None:
            self._window.close()

    def do_window_removed(self, window) -> None:
        if window is self._window:
            self._window = None
        Adw.Application.do_window_removed(self, window)

    def do_shutdown(self) -> None:
        if self._controller is not None:
            self._controller.shutdown()
            self._controller = None
        Adw.Application.do_shutdown(self)


def main(argv: Optional[list[str]] = None) -> int:
    """Run the Propan Track GTK application."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s:%(name)s:%(message)s",
    )
    GLib.set_application_name(APP_NAME)
    GLib.set_prgname(APP_ID)
    app = PropanTrackApplication()
    return app.run(argv if argv is not None else sys.argv)
