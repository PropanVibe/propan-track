"""Captured card identity and the ordering of copy and save requests."""

from dataclasses import dataclass, replace
from typing import Protocol

from propan_track.core.models import PlaybackState, TrackSnapshot

NEUTRAL = (0.63, 0.14)
DISC_TONES = ((.60, .52), (.41, .42), (.99, .48))


class Artwork(Protocol):
    @property
    def uri(self) -> str: ...

    @property
    def file_digest(self) -> bytes | None: ...

    @property
    def tone(self) -> tuple[float, float]: ...


@dataclass(frozen=True)
class Card:
    track: TrackSnapshot = TrackSnapshot()
    status: PlaybackState = PlaybackState.NO_SOURCE
    artwork: Artwork | None = None
    original: TrackSnapshot | None = None
    artwork_pending: bool = False
    disc_tone: tuple[float, float] = NEUTRAL

    def capture(self):
        """A captured disc is the final artwork for this snapshot."""
        return replace(self, artwork_pending=False) if self.artwork_pending else self

    @property
    def text_key(self):
        # Late artwork, duration and player display names don't change copy text.
        t = self.track
        return t.source_id, t.track_id, t.title, t.artists, t.album, t.source_uri

    @property
    def image_key(self):
        return self.track, self.artwork, self.tone

    @property
    def tone(self):
        return self.artwork.tone if self.artwork else self.disc_tone

    @property
    def usable(self):
        return self.track.has_usable_metadata

    @property
    def can_export_artwork(self):
        return self.usable and self.artwork is not None and not self.artwork_pending

    @property
    def held(self):
        return self.original is not None

    @property
    def edited(self):
        return self.held and self.track != self.original


@dataclass(frozen=True)
class ArtworkKey:
    artwork: Artwork


class CardOutputs:
    """One running encoding, one latest clipboard intent and one independent save."""

    def __init__(self, encoder):
        self.encoder = encoder
        self.running = None
        self.copy = self.save = None
        self.closed = False

    def request(self, card, save, callback, *, artwork=False):
        if self.closed:
            return
        if artwork and not card.can_export_artwork:
            return
        if save and self.save is not None:
            return
        if not save:
            self.cancel_copy()
        try:
            key = ArtworkKey(card.artwork) if artwork else self.encoder.key_for(card)
        except Exception:
            callback(None)
            raise
        if save:
            self.save = (key, callback)
        else:
            self.copy = (key, callback)
        self._next()

    @property
    def pending(self):
        return self.copy is not None or self.save is not None

    def cancel_copy(self):
        self.copy = None

    def close(self):
        self.closed = True
        self.running = self.copy = self.save = None

    def _next(self):
        pending = self.save or self.copy
        if not pending or self.running is not None:
            return
        self.running = pending
        try:
            self.encoder.prepare(pending[0], lambda output: self._ready(pending, output))
        except Exception:
            # An adapter may fail to start, or call us synchronously and
            # propagate a consumer error. Never finish the next job by mistake.
            if self.running is pending:
                self._ready(pending, None)
            raise

    def _ready(self, job, output):
        if self.running is not job:
            return

        def deliver(destination):
            pending = getattr(self, destination)
            if pending and pending[0] == job[0]:
                setattr(self, destination, None)
                pending[1](output)

        try:
            try:
                deliver("copy")
            finally:
                deliver("save")
        finally:
            self.running = None
            self._next()
