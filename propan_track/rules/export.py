"""Prepared PNG and final-name consent. Choosers and file IO are adapters."""

from enum import Enum, auto
import re


def filename_base(track, reserved=0):
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", track.combined_display)
    # Bidirectional controls can visually disguise the final extension.
    base = re.sub(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", base)
    return base.encode()[:180-reserved].decode(errors="ignore").strip(" .")


def final_name(name):
    return name if name.lower().endswith(".png") else name.rstrip(".") + ".png"


class ExportState(Enum):
    CHOOSING = auto()
    CONFIRMING = auto()
    WRITING = auto()
    RETRY = auto()
    COMPLETE = auto()
    CANCELLED = auto()


class PreparedExport:
    """One independently prepared save; CardOutputs still orders preparation.

    A chooser response consents only to that exact destination. Adding a suffix
    requires another chooser response before IO. A retry reuses the same bytes.
    """

    def __init__(self, png, name):
        self.png, self.name = png, name
        self.destination = None
        self.state = ExportState.CHOOSING

    def select(self, destination, name):
        if self.state in (ExportState.CANCELLED, ExportState.COMPLETE, ExportState.WRITING):
            return False
        self.name = final_name(name)
        if self.name != name:
            self.destination = None
            self.state = ExportState.CONFIRMING
            return False
        self.destination = destination
        self.state = ExportState.CHOOSING
        return True

    def cancel(self):
        if self.state != ExportState.COMPLETE:
            self.state = ExportState.CANCELLED
            self.destination = None

    def write(self, writer, finished):
        if self.state != ExportState.CHOOSING or self.destination is None:
            return
        self.state = ExportState.WRITING

        active = True

        def done(success):
            nonlocal active
            if not active or self.state != ExportState.WRITING:
                return
            active = False
            self.state = ExportState.COMPLETE if success else ExportState.RETRY
            finished(success, self.destination)

        try:
            writer.write(self.destination, self.png, done)
        except Exception:
            # Release the attempt even if submission failed synchronously.
            # A failure inside finished must never be reported a second time.
            done(False)
            raise
