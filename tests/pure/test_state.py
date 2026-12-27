"""Automatic and manual selection, including disconnected players."""

import unittest

from propan_track.core.models import PlaybackState, TrackSnapshot
from propan_track.core.state import TrackStateManager


class TestTrackStateManager(unittest.TestCase):
    def test_automatic_source_selection_and_repeated_metadata(self) -> None:
        mgr = TrackStateManager()
        s1 = TrackSnapshot.from_raw(title="Track A", artists=["Artist A"])
        s2 = TrackSnapshot.from_raw(title="Track B", artists=["Artist B"])

        self.assertTrue(mgr.upsert_source("p1", "Firefox", PlaybackState.PAUSED, s1))
        self.assertEqual(mgr.active_source_id, "p1")

        # Repeated identical event should return False.
        self.assertFalse(mgr.upsert_source("p1", "Firefox", PlaybackState.PAUSED, s1))

        # A playing source should take over from a paused one.
        self.assertTrue(mgr.upsert_source("p2", "Spotify", PlaybackState.PLAYING, s2))
        self.assertEqual(mgr.active_source_id, "p2")

        # Unrelated paused player emitting metadata must not steal focus.
        s1_new = TrackSnapshot.from_raw(title="Track A2", artists=["Artist A"])
        mgr.upsert_source("p1", "Firefox", PlaybackState.PAUSED, s1_new)
        self.assertEqual(mgr.active_source_id, "p2")

    def test_manual_selection_and_disappearance(self) -> None:
        mgr = TrackStateManager()
        s1 = TrackSnapshot.from_raw(title="Track A", artists=["Artist A"])
        s2 = TrackSnapshot.from_raw(title="Track B", artists=["Artist B"])

        mgr.upsert_source("p1", "Firefox", PlaybackState.PAUSED, s1)
        mgr.upsert_source("p2", "Spotify", PlaybackState.PLAYING, s2)
        self.assertTrue(mgr.select_manual_source("p1"))
        self.assertEqual(mgr.active_source_id, "p1")

        # Manual source disappears -> returns to automatic selection (p2).
        self.assertTrue(mgr.remove_source("p1"))
        self.assertIsNone(mgr.manual_source_id)
        self.assertEqual(mgr.active_source_id, "p2")

        # Last source disappears -> retains snapshot with DISCONNECTED.
        self.assertTrue(mgr.remove_source("p2"))
        state = mgr.selected
        self.assertEqual(state.playback_state, PlaybackState.DISCONNECTED)
        self.assertEqual(state.snapshot, s2)

    def test_empty_new_player_cannot_inherit_previous_song(self):
        mgr = TrackStateManager()
        mgr.upsert_source("a", "A", PlaybackState.PLAYING, TrackSnapshot(title="Track A"))
        mgr.upsert_source("b", "B", PlaybackState.PLAYING, TrackSnapshot())
        self.assertEqual(mgr.selected.source_id, "a")
        mgr.remove_source("a")
        self.assertEqual(mgr.selected.source_id, "b")
        self.assertFalse(mgr.selected.snapshot.has_usable_metadata)
        mgr.remove_source("b")
        self.assertIsNone(mgr.selected)

    def test_playing_before_paused_then_usefulness_before_recency(self):
        mgr = TrackStateManager()
        song = TrackSnapshot(title="Песня")
        internal = TrackSnapshot.from_raw(title="moz-extension://example/page")
        mgr.upsert_source("a", "A", PlaybackState.PLAYING, song)
        mgr.upsert_source("b", "B", PlaybackState.PLAYING, internal)
        self.assertEqual(mgr.active_source_id, "a")
        mgr.select_manual_source("b")
        self.assertFalse(mgr.selected.snapshot.has_usable_metadata)
        mgr.select_manual_source(None)
        self.assertEqual(mgr.active_source_id, "a")
        mgr.upsert_source("b", "B", PlaybackState.PLAYING, song)
        self.assertEqual(mgr.active_source_id, "b")
        mgr.upsert_source("b", "B", PlaybackState.PLAYING, internal)
        self.assertEqual(mgr.active_source_id, "a")
        mgr.upsert_source("a", "A", PlaybackState.PAUSED, song)
        self.assertEqual(mgr.active_source_id, "b")
        self.assertFalse(mgr.selected.snapshot.has_usable_metadata)

    def test_empty_stopped_menu_entry_and_manual_recovery(self):
        mgr = TrackStateManager()
        song = TrackSnapshot(title="A")
        empty = TrackSnapshot(track_id="/track")
        mgr.upsert_source("a", "Chrome", PlaybackState.PLAYING, song)
        mgr.upsert_source("b", "Chrome", PlaybackState.STOPPED, empty)
        first, second = mgr.sources
        self.assertEqual(mgr.menu_sources, [first])
        self.assertTrue(mgr.upsert_source("b", "Chrome", PlaybackState.STOPPED, song))
        self.assertEqual(mgr.menu_sources, mgr.sources)
        self.assertTrue(mgr.upsert_source("b", "Chrome", PlaybackState.STOPPED, empty))
        self.assertEqual(mgr.menu_sources, [first])
        mgr.upsert_source("b", "Chrome", PlaybackState.PAUSED, song)
        self.assertEqual(mgr.menu_sources, mgr.sources)
        mgr.select_manual_source("b")
        mgr.upsert_source("b", "Chrome", PlaybackState.STOPPED, empty)
        self.assertEqual(mgr.menu_sources, [first, second])
        self.assertEqual(mgr.active_source_id, "b")
        mgr.upsert_source("b", "Chrome", PlaybackState.STOPPED, TrackSnapshot(artists=("B",)))
        self.assertEqual(mgr.selected.incarnation, second.incarnation)
        self.assertEqual(mgr.selected.snapshot.artists, ("B",))
        mgr.select_manual_source(None)
        self.assertEqual(mgr.active_source_id, "a")
        self.assertEqual(mgr.menu_sources, mgr.sources)

    def test_latest_playing_transition_with_identical_names(self):
        mgr = TrackStateManager()
        for key in ("first", "second", "first"):
            mgr.upsert_source(key, "Плеер", PlaybackState.PLAYING, TrackSnapshot(title=key))
        self.assertEqual(mgr.active_source_id, "second")
        mgr.upsert_source("first", "Плеер", PlaybackState.PAUSED, TrackSnapshot(title="A"))
        mgr.upsert_source("first", "Плеер", PlaybackState.PLAYING, TrackSnapshot(title="B"))
        self.assertEqual(mgr.active_source_id, "first")
        mgr.select_manual_source("second")
        self.assertEqual(mgr.selected.snapshot.title, "second")
        mgr.select_manual_source(None)
        self.assertEqual(mgr.selected.snapshot.title, "B")
