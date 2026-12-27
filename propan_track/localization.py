"""Process-local gettext bindings. Never search the working directory."""

import gettext
import os
import re
from pathlib import Path

from propan_track.rules.export import filename_base

ROOT = Path(__file__).resolve().parents[1]
LOCALE = (Path("/usr/share/locale") if ROOT == Path("/usr/share/propan-track")
          else ROOT / "build/locale")


def _preferences():
    # English is the source, so gettext cannot find an English MO to stop at.
    languages = os.environ.get("LANGUAGE", "").split(":")
    for index, language in enumerate(languages):
        if re.fullmatch(r"en(?:[-_.@].*)?", language, re.IGNORECASE):
            return languages[:index]
    return None  # Use gettext's normal environment lookup.


_catalog = gettext.translation("propan-track", localedir=LOCALE, languages=_preferences(), fallback=True)
_ = _catalog.gettext
pgettext = _catalog.pgettext


def filename(track, *, artwork=False):
    """Keep the original byte limit including the translated prefix."""
    cover = pgettext("PNG filename", "Cover")
    prefix = cover + " — " if artwork else ""
    base = filename_base(track, len(prefix.encode()))
    stem = prefix + base if base else (cover if artwork else pgettext("PNG filename", "Card"))
    return stem + ".png"
