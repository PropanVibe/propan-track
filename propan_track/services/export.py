"""Gio file writer. Consent, bytes and retry are owned by PreparedExport."""

from gi.repository import Gio, GLib


class GioFileWriter:
    def __init__(self, cancellable):
        self.cancellable = cancellable

    def write(self, target, png, callback):
        def written(file, result):
            try:
                success, _ = file.replace_contents_finish(result)
            except GLib.Error:
                success = False
            if not self.cancellable.is_cancelled():
                callback(success)

        try:
            target.replace_contents_bytes_async(png, None, False, Gio.FileCreateFlags.REPLACE_DESTINATION,
                                                self.cancellable, written)
        except (GLib.Error, OSError):
            if not self.cancellable.is_cancelled():
                callback(False)
