"""Immutable metadata models and normalization helpers."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import math
import re
import unicodedata
from typing import Any, Iterable, Optional
from urllib.parse import urlparse


class PlaybackState(Enum):
    """Playback and connection state for a media source."""

    NO_SOURCE = "no_source"
    PLAYING = "playing"
    PAUSED = "paused"
    STOPPED = "stopped"
    DISCONNECTED = "disconnected"


def normalize_text(value: Any) -> Optional[str]:
    """Normalize a single metadata string without altering its content."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped if stripped else None


def display_text(value: Optional[str]) -> Optional[str]:
    return " ".join((value or "").split()) or None


def comparison_key(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def media_field(value: Any) -> Optional[str]:
    """Drop whole extension document URIs only on input, never on edits."""
    text = normalize_text(value)
    if text and re.fullmatch(r"(?:chrome|moz)-extension://[^\s/?#]\S*", text, re.I):
        return None
    return text


def normalize_artists(value: Any) -> tuple[str, ...]:
    """Normalize an artist field (string or iterable of strings) into a tuple."""
    if value is None:
        return ()
    if isinstance(value, str):
        cleaned = normalize_text(value)
        return (cleaned,) if cleaned else ()
    if isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray, dict)):
        result: list[str] = []
        for item in value:
            cleaned = normalize_text(item)
            if cleaned:
                result.append(cleaned)
        return tuple(result)
    return ()


MAX_DURATION_US = 24 * 3600 * 1_000_000  # 24 hours


def normalize_duration_us(value: Any) -> Optional[int]:
    """Normalize MPRIS microsecond duration into a positive integer or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 < value <= MAX_DURATION_US else None
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        ival = int(value)
        return ival if 0 < ival <= MAX_DURATION_US else None
    return None


def format_duration_us(duration_us: Optional[int]) -> Optional[str]:
    """Format a normalized microsecond duration as M:SS or H:MM:SS."""
    normalized = normalize_duration_us(duration_us)
    if normalized is None:
        return None
    total_seconds = normalized // 1_000_000
    if total_seconds <= 0:
        return None
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def is_http_uri(uri: Optional[str]) -> bool:
    """Return True if uri is a valid HTTP or HTTPS URL with a host."""
    if not uri:
        return False
    try:
        parsed = urlparse(uri)
        if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in uri) or "\\" in uri:
            return False
        if not parsed.hostname or parsed.username is not None or parsed.port == 0:
            return False
    except ValueError:
        return False
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


@dataclass(frozen=True)
class TrackSnapshot:
    """Immutable snapshot of track metadata."""

    title: Optional[str] = None
    artists: tuple[str, ...] = ()
    album: Optional[str] = None
    artwork_uri: Optional[str] = None
    source_uri: Optional[str] = None
    duration_us: Optional[int] = None
    source_id: Optional[str] = None
    source_name: Optional[str] = None
    track_id: Optional[str] = None

    @classmethod
    def from_raw(
        cls,
        *,
        title: Any = None,
        artists: Any = None,
        album: Any = None,
        artwork_uri: Any = None,
        source_uri: Any = None,
        duration_us: Any = None,
        source_id: Any = None,
        source_name: Any = None,
        track_id: Any = None,
    ) -> "TrackSnapshot":
        """Construct a normalized TrackSnapshot from untrusted raw values."""
        return cls(
            title=media_field(title),
            artists=tuple(a for a in normalize_artists(artists) if media_field(a)),
            album=media_field(album),
            artwork_uri=media_field(artwork_uri),
            source_uri=media_field(source_uri),
            duration_us=normalize_duration_us(duration_us),
            source_id=normalize_text(source_id),
            source_name=media_field(source_name),
            track_id=normalize_text(track_id),
        )

    @property
    def has_usable_metadata(self) -> bool:
        """Return True if at least title or artist is present."""
        return bool(self.title or self.artists)

    @property
    def original_artists(self) -> str:
        return ", ".join(self.artists)

    @property
    def display_artists(self) -> tuple[str, ...]:
        names = {}
        for artist in self.artists:
            name = display_text(artist)
            if name:
                names.setdefault(comparison_key(name), name)
        return tuple(names.values())

    @property
    def artists_display(self) -> Optional[str]:
        return ", ".join(self.display_artists) or None

    @property
    def title_display(self) -> Optional[str]:
        title = display_text(self.title)
        names = self.display_artists
        if not title or not names:
            return title
        prefixes = [", ".join(names)]
        if len(names) < len(self.artists):
            # Some players repeat the entire structured list in the title.
            prefixes.append(display_text(self.original_artists))
        for artists in prefixes:
            # Count words, not code points. NFC and case folding can change length.
            words = artists.count(" ") + 1
            parts = title.split(" ", words + 1)
            if (len(parts) == words + 2 and parts[words] in ("-", "–", "—")
                    and comparison_key(" ".join(parts[:words])) == comparison_key(artists)):
                return parts[-1]
        return title

    @property
    def combined_display(self) -> str:
        return " — ".join(filter(None, (self.artists_display, self.title_display)))

    @property
    def album_display(self) -> Optional[str]:
        album = display_text(self.album)
        if album:
            for title in (self.title_display, display_text(self.title)):
                if title and comparison_key(album) == comparison_key(title):
                    return None
        return album

    @property
    def duration_display(self) -> Optional[str]:
        """Format duration_us as M:SS or H:MM:SS."""
        return format_duration_us(self.duration_us)

    @property
    def display_lines(self):
        return self.artists_display, self.title_display, self.album_display or self.duration_display

    @property
    def http_source_uri(self) -> Optional[str]:
        """Return source_uri if it is a valid HTTP/HTTPS URL."""
        if is_http_uri(self.source_uri):
            return self.source_uri
        return None

    def with_edits(
        self,
        *,
        title: Any = None,
        artists: Any = None,
        album: Any = None,
    ) -> "TrackSnapshot":
        """Return a copy with user-edited title, artists, and album."""
        return replace(
            self,
            title=normalize_text(title),
            artists=normalize_artists(artists),
            album=normalize_text(album),
        )


@dataclass(frozen=True)
class MediaSourceInfo:
    """State of a single discovered MPRIS media source."""

    source_id: str
    display_name: str
    playback_state: PlaybackState
    snapshot: TrackSnapshot
    last_playing_seq: int = 0
    incarnation: int = 0
