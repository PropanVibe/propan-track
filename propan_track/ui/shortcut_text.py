"""Localized presentation of typed shortcut outcomes."""

from propan_track.localization import _
from propan_track.rules.shortcut import Reason

TEXT = {
    Reason.RECORD: _("Press Super, Ctrl or Alt\nwith a letter, number or F1⁠–⁠F12."),
    Reason.RELEASE: _("Release the keys."),
    Reason.ADD_MODIFIER: _("Add Super, Ctrl or Alt."),
    Reason.AMBIGUOUS: _("Several keys pressed. Try the shortcut again."),
    Reason.DENIED: _("GNOME denied keyboard capture."),
    Reason.DISABLE: _("To disable the shortcut,\nclick “Apply”."),
    Reason.STALE: _("The setting changed. Close and reopen this dialog."),
    Reason.UNAVAILABLE: _("Set the shortcut in GNOME keyboard settings."),
    Reason.CHANGED: _("The shortcut changed. Check the current setting."),
    Reason.CONFLICT: _("Shortcut already in use"),
    Reason.INCOMPLETE: _("Could not check GNOME shortcuts. Try again."),
    Reason.LAYOUT: _("Could not identify the key. Try a different layout or shortcut."),
    Reason.FAILED: _("Could not save the shortcut. Try again."),
    Reason.UNCERTAIN: _("Could not confirm the rollback. Check the shortcut in GNOME Settings."),
    Reason.RESERVED: _("This shortcut is reserved for text editing, windows or the system."),
    Reason.INVALID: _("Use a letter, number or F1–F12 with Super, Ctrl or Alt."),
    Reason.LAUNCHER: _("Check that Propan Track is installed and listed in the applications menu."),
    Reason.GNOME_ONLY: _("Keyboard shortcuts require GNOME. Open keyboard settings."),
    Reason.OWNERSHIP: _("This entry is already in use. Check keyboard settings."),
    Reason.EXTERNAL: _("GNOME Settings manages this shortcut."),
    Reason.WRITE_LOCKED: _("System settings prevent changes to shortcuts."),
    Reason.OPEN_SETTINGS: _("Open Keyboard in System Settings."),
}


def message(reason, context=""):
    text = TEXT[reason]
    return _("{message}.\n{owner}").format(message=text, owner=context) if context else text
