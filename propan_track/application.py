"""Own one live input and at most one frozen working copy."""

from dataclasses import replace
from random import choice

from propan_track.core.cards import Card, DISC_TONES, NEUTRAL
from propan_track.core.models import PlaybackState, TrackSnapshot
from propan_track.core.state import TrackStateManager


def _same_track(previous, track):
    # Only additions to a stable title are refinements. Browsers reuse IDs.
    if previous.source_id != track.source_id or previous.title != track.title:
        return False
    for old, new in ((previous.track_id, track.track_id),
                     (previous.source_uri, track.source_uri),
                     (previous.artists, track.artists)):
        if old != new and (old or not track.title):
            return False
    return True


def _same_artwork(card, track):
    previous = card.track
    if not _same_track(previous, track):
        return False
    if previous.artwork_uri == track.artwork_uri and (track.artwork_uri or not card.artwork):
        return True
    # Firefox may omit artUrl while adding details. Only bridge this gap
    # with the decoded image, its actual origin and stable known details.
    if not (card.artwork and previous.track_id == track.track_id == "/org/mpris/MediaPlayer2/firefox"
            and track.title and track.source_uri and previous.source_uri == track.source_uri
            and (not previous.album or previous.album == track.album)
            and (not previous.duration_us or previous.duration_us == track.duration_us)):
        return False
    if not previous.artwork_uri:
        return not track.artwork_uri or track.artwork_uri == card.artwork.uri
    return (not track.artwork_uri and (previous.artists, previous.album, previous.duration_us)
            != (track.artists, track.album, track.duration_us))


def _chromium(track):
    return ((track.track_id or "").startswith("/org/chromium/MediaPlayer2/")
            or (track.source_id or "").split(".")[0] == "chromium")


class ApplicationController:
    def __init__(self, artwork, media):
        self.state = TrackStateManager()
        self.art = artwork
        self.mpris = media
        self.live = Card()
        self._held = None
        self._browser_files = {}
        self._generation = None
        self.changed = lambda: None

    def start(self):
        return self.mpris.start()

    def shutdown(self):
        self.changed = lambda: None
        self._generation = None
        self.mpris.shutdown()
        self.art.shutdown()

    @property
    def card(self):
        return self._held or self.live

    def select(self, source_id):
        if self.state.select_manual_source(source_id):
            self._refresh()

    def update(self, source_id, name, status, track):
        track = replace(track, source_id=source_id, source_name=name)
        # Keep one fingerprint per incarnation, including while unselected.
        # An empty or intermediate URI says nothing about the last file's bytes.
        if source_id in self._browser_files and not _same_track(self.state.snapshot_for(source_id), track):
            digest, _ = self._browser_files[source_id]
            self._browser_files[source_id] = digest, True
        if self.state.upsert_source(source_id, name, status, track):
            self._refresh()

    def remove(self, source_id):
        self._browser_files.pop(source_id, None)
        if self.state.remove_source(source_id):
            self._refresh()

    def _refresh(self):
        src = self.state.selected
        track = src.snapshot if src else TrackSnapshot()
        status = src.playback_state if src else PlaybackState.NO_SOURCE
        reconnected = (self.live.status == PlaybackState.DISCONNECTED
                       and status != PlaybackState.DISCONNECTED)
        if status == PlaybackState.DISCONNECTED:
            if self.live.artwork_pending:
                self._generation = self.art.request(None, self._loaded)
            self.live = replace(self.live.capture(), status=status)
        elif not reconnected and _same_artwork(self.live, track):
            if self.live.track is not track or self.live.status != status:
                self.live = replace(self.live, track=track, status=status)
                # A browser ID can arrive after the first decoded file.
                if self.live.artwork and _chromium(track) and self.live.artwork.file_digest:
                    self._browser_files[track.source_id] = self.live.artwork.file_digest, False
        else:
            uri = track.artwork_uri if track.has_usable_metadata else None
            tone = choice(DISC_TONES) if track.has_usable_metadata and not uri else NEUTRAL
            self.live = Card(track, status, artwork_pending=bool(uri), disc_tone=tone)
            digest, stale = self._browser_files.get(track.source_id, (None, False))
            self._generation = self.art.request(uri, self._loaded, reject_digest=digest if stale else None)
        self.changed()

    def _loaded(self, generation, artwork):
        if generation != self._generation or not self.live.artwork_pending:
            return
        track = self.live.track
        sid = track.source_id
        if artwork and (sid in self._browser_files or _chromium(track)) and artwork.file_digest:
            if self._browser_files.get(sid) == (artwork.file_digest, True):
                artwork = None
            else:
                self._browser_files[sid] = artwork.file_digest, False
        self.live = replace(self.live, artwork=artwork, artwork_pending=False)
        if not self._held:
            self.changed()

    def toggle_hold(self, card):
        if card.usable:
            self._held = None if card.held else replace(card.capture(), original=card.track)
            self.changed()

    def edit(self, card, title, artists, album):
        if (artists or "").strip() == card.track.original_artists:
            artists = card.track.artists
        edited = card.track.with_edits(title=title, artists=artists, album=album)
        if edited.has_usable_metadata and edited != card.track:
            self._held = replace(card.capture(), track=edited, original=card.original or card.track)
            self.changed()

    def reset(self, card):
        if card.edited:
            self._held = replace(card, track=card.original)
            self.changed()
