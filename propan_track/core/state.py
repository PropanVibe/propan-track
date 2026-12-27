"""Event-driven live selection. Holding a card never stops live selection."""

from dataclasses import replace
from typing import Optional

from propan_track.core.models import MediaSourceInfo, PlaybackState, TrackSnapshot


class TrackStateManager:
    def __init__(self):
        self._sources: dict[str, MediaSourceInfo] = {}
        self._playing_seq = self._incarnation = 0
        self._manual_source_id = None
        self.selected: MediaSourceInfo | None = None

    @property
    def sources(self):
        return list(self._sources.values())

    @property
    def menu_sources(self):
        return [s for s in self._sources.values()
                if s.playback_state != PlaybackState.STOPPED or s.snapshot.has_usable_metadata
                or s.source_id == self._manual_source_id]

    @property
    def active_source_id(self):
        if self.selected and self.selected.source_id in self._sources:
            return self.selected.source_id
        return None

    @property
    def manual_source_id(self) -> Optional[str]:
        return self._manual_source_id

    def snapshot_for(self, source_id):
        return self._sources[source_id].snapshot

    def upsert_source(
        self,
        source_id: str,
        display_name: str,
        playback_state: PlaybackState,
        snapshot: TrackSnapshot,
    ) -> bool:
        """Add or update a media source. Returns True if display state may have changed."""
        prev = self._sources.get(source_id)
        seq = prev.last_playing_seq if prev else 0
        transitioned_to_playing = (
            playback_state == PlaybackState.PLAYING
            and (prev is None or prev.playback_state != PlaybackState.PLAYING)
        )
        if transitioned_to_playing:
            self._playing_seq += 1
            seq = self._playing_seq

        if (
            prev is not None
            and prev.display_name == display_name
            and prev.playback_state == playback_state
            and prev.snapshot == snapshot
        ):
            return False

        if prev is None:
            self._incarnation += 1
        info = MediaSourceInfo(
            source_id=source_id,
            display_name=display_name,
            playback_state=playback_state,
            snapshot=snapshot,
            last_playing_seq=seq,
            incarnation=prev.incarnation if prev else self._incarnation,
        )
        selected = self.selected
        self._sources[source_id] = info
        usability_changed = prev is not None and prev.snapshot.has_usable_metadata != snapshot.has_usable_metadata
        if prev is None or prev.playback_state != playback_state or usability_changed or prev is selected:
            self._select()
        # Background titles are sampled when the source menu opens.
        return (selected is not self.selected or prev is None or prev.display_name != display_name
                or prev.playback_state != playback_state
                or (playback_state == PlaybackState.STOPPED and usability_changed))

    def remove_source(self, source_id: str) -> bool:
        if not self._sources.pop(source_id, None):
            return False
        if self._manual_source_id == source_id:
            self._manual_source_id = None
        self._select()
        return True

    def select_manual_source(self, source_id: str | None) -> bool:
        if source_id is not None and source_id not in self._sources:
            return False
        if self._manual_source_id == source_id:
            return False
        self._manual_source_id = source_id
        self._select()
        return True

    def _select(self):
        if self._manual_source_id:
            self.selected = self._sources[self._manual_source_id]
        elif self._sources:
            def priority(src):
                playing = src.playback_state == PlaybackState.PLAYING
                return (playing, src.snapshot.has_usable_metadata,
                        src.last_playing_seq if playing else 0, src.source_id == self.active_source_id)

            self.selected = max(self._sources.values(), key=priority)
        elif self.selected and self.selected.snapshot.has_usable_metadata:
            self.selected = replace(self.selected, playback_state=PlaybackState.DISCONNECTED)
        else:
            self.selected = None
