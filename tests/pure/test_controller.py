"""Controller ordering, held snapshots and edits."""

from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from propan_track.application import ApplicationController
from propan_track.core.cards import DISC_TONES, NEUTRAL
from propan_track.core.models import PlaybackState, TrackSnapshot
from tests.fakes import Artwork, Media


class TestCard(unittest.TestCase):
    def setUp(self):
        self.c = ApplicationController(Artwork(), Media())
        self.addCleanup(self.c.shutdown)
        self.c.update("a", "Player A", PlaybackState.PLAYING,
                      TrackSnapshot(title="Song", artists=("First", "Second")))

    def test_disc_tone_belongs_to_the_visible_track(self):
        c = self.c
        first = TrackSnapshot(title="Один")
        with patch("propan_track.application.choice", side_effect=DISC_TONES) as choose:
            c.update("a", "Player A", PlaybackState.PLAYING, first)
            captured = c.card
            c.update("a", "Player A", PlaybackState.PAUSED, replace(first, duration_us=26000000))
            self.assertEqual(c.card.tone, DISC_TONES[0])
            choose.assert_called_once_with(DISC_TONES)
            c.update("a", "Player A", PlaybackState.PLAYING, TrackSnapshot(title="Два"))
            self.assertEqual(c.card.tone, DISC_TONES[1])
            c.edit(captured, "Правка", None, None)
            self.assertEqual(c.card.tone, DISC_TONES[0])
            c.reset(c.card)
            self.assertEqual(c.card.image_key, captured.image_key)
            c.toggle_hold(c.card)
            c.update("a", "Player A", PlaybackState.PLAYING, TrackSnapshot())
            self.assertEqual(c.card.tone, NEUTRAL)

    def test_hold_edit_reset_and_return(self):
        c = self.c
        start = c.card
        c.toggle_hold(start)
        c.update("b", "Player B", PlaybackState.PLAYING, TrackSnapshot(title="New"))
        c.remove("a")
        self.assertEqual(c.card.track, start.track)
        self.assertTrue(c.card.held)
        c.edit(c.card, "Edited", "First, Second", "Album")
        self.assertTrue(c.card.edited)
        self.assertEqual(c.card.track.artists, start.track.artists)
        self.assertEqual(c.card.track.source_name, "Player A")
        c.reset(c.card)
        self.assertFalse(c.card.edited)
        self.assertEqual(c.card.track, start.track)
        c.toggle_hold(c.card)
        self.assertEqual(c.card.track.title, "New")
        self.assertEqual(c.card.track.source_name, "Player B")

    def test_edit_from_open_dialog_captures_original(self):
        c = self.c
        start = c.card
        c.update("a", "Player A", PlaybackState.PAUSED, TrackSnapshot(title="Other"))
        c.edit(start, "Clean Title", "Clean Artist", None)
        self.assertEqual(c.card.track.combined_display, "Clean Artist — Clean Title")
        self.assertEqual(c.card.original, start.track)
        c.toggle_hold(c.card)
        self.assertEqual(c.card.track.title, "Other")

    def test_reused_url_out_of_order_art_and_pending_hold(self):
        c = self.c
        calls = []
        c.art._start = lambda gen, uri, deliver: calls.append((gen, deliver))
        for title in "ABC":
            track = TrackSnapshot(title=title, artwork_uri="file:///same.png")
            c.update("a", "Player A", PlaybackState.PLAYING, track)
        c.update("a", "Player A", PlaybackState.PAUSED, track)
        self.assertEqual(len(calls), 3)
        pending = c.card
        c.toggle_hold(pending)
        for i in (1, 2, 0):
            gen, callback = calls[i]
            c.art._deliver(gen, "ABC"[i], callback)
        self.assertIsNone(pending.artwork)
        self.assertIsNone(c.card.artwork)
        c.toggle_hold(c.card)
        self.assertEqual((c.card.track.title, c.card.artwork), ("C", "C"))

    def test_unchanged_edit_does_not_hold(self):
        self.c.edit(self.c.card, " Song ", "First, Second ", " ")
        self.assertFalse(self.c.card.held)
        self.c.edit(self.c.card, "", "", "Album only")
        self.assertFalse(self.c.card.held)

    def test_refinements_reuse_pending_and_ready_art_but_not_across_tracks(self):
        c = self.c
        c.art.request = Mock(side_effect=range(1, 10))

        def show(track):
            c.update("a", "Browser", PlaybackState.PLAYING, track)

        first = TrackSnapshot(title="Song", track_id="/one", artwork_uri="file:///shared")
        show(first)
        detailed = replace(first, artists=("Artist",), duration_us=125000000)
        show(detailed)
        self.assertTrue(c.live.artwork_pending)
        c.art.request.call_args.args[1](1, "cover")
        show(replace(detailed, album="Album"))
        self.assertEqual(c.art.request.call_count, 1)
        self.assertEqual(c.live.artwork, "cover")
        self.assertEqual(c.live.track.album, "Album")
        for index, track in enumerate((replace(detailed, title="Next"),
                                       replace(detailed, title="Next", track_id="/two")), 2):
            show(track)
            self.assertEqual(c.art.request.call_count, index)
            self.assertIsNone(c.live.artwork)
            c.art.request.call_args.args[1](index, "new")
        c.remove("a")
        show(track)
        self.assertTrue(c.live.artwork_pending)
        self.assertIsNone(c.live.artwork)
        self.assertEqual(c.art.request.call_count, 4)

    def test_pending_hold_is_a_finished_disc_until_return(self):
        c = self.c
        c.art.request = Mock(side_effect=[1, 2, 3])
        first = TrackSnapshot(title="A", artwork_uri="file:///shared")
        c.update("a", "Player", PlaybackState.PLAYING, first)
        complete = c.art.request.call_args.args[1]
        c.toggle_hold(c.card)
        held = c.card
        self.assertFalse(held.artwork_pending)
        self.assertTrue(c.live.artwork_pending)
        c.update("a", "Player", PlaybackState.PLAYING, replace(first, title="B"))
        complete(1, "late A")
        self.assertIsNone(c.live.artwork)
        complete(2, "B")
        self.assertIs(c.card, held)
        self.assertIsNone(c.card.artwork)
        c.toggle_hold(c.card)
        self.assertEqual((c.card.track.title, c.card.artwork), ("B", "B"))
        c.update("a", "Player", PlaybackState.PLAYING, replace(first, title="C"))
        c.edit(c.card, "Edited", None, None)
        self.assertFalse(c.card.artwork_pending)
        c.toggle_hold(c.card)
        self.assertTrue(c.card.artwork_pending)
        complete(3, None)
        self.assertFalse(c.card.artwork_pending)
        self.assertEqual(c.card.track.combined_display, "C")
        self.assertIsNone(c.card.artwork)

    def test_late_url_keeps_ready_art_without_weakening_replacement(self):
        c = self.c
        calls = []
        c.art._start = lambda g, uri, done: calls.append((g, done))

        def show(track):
            c.update("a", "Same", PlaybackState.PLAYING, track)

        original = TrackSnapshot(title="Song", artists=("A",), track_id="/same", artwork_uri="file:///x")
        show(original)
        gen, done = calls[-1]
        done(gen, "art")
        added = replace(original, source_uri="https://example.org/a")
        show(added)
        self.assertEqual((len(calls), c.live.artwork, c.live.track.http_source_uri),
                         (1, "art", added.source_uri))
        for index, changed in enumerate((replace(added, source_uri="https://example.org/b"),
                                         original, replace(original, artists=("B",)),
                                         replace(original, track_id=None)), 2):
            show(changed)
            self.assertEqual(len(calls), index)
            self.assertTrue(c.live.artwork_pending)
            self.assertIsNone(c.live.artwork)
            gen, done = calls[-1]
            done(gen, str(index))
        show(original)
        self.assertEqual(c.live.artwork, "5")
        c.remove("a")
        self.assertEqual(c.live.status, PlaybackState.DISCONNECTED)
        show(original)
        self.assertTrue(c.live.artwork_pending)
        self.assertIsNone(c.live.artwork)

    def test_disconnect_and_close_cancel_pending_live_generation(self):
        c = self.c
        calls = []
        c.art._start = lambda g, uri, done: calls.append((g, done))
        for stop in (lambda: c.remove("a"), c.shutdown):
            c.update("a", "A", PlaybackState.PLAYING, TrackSnapshot(title="A", artwork_uri="file:///a"))
            gen, done = calls[-1]
            stop()
            card = c.live
            done(gen, "late")
            self.assertIs(c.live, card)
            self.assertFalse(card.can_export_artwork)

    def test_seeded_live_held_and_out_of_order_generations(self):
        from random import Random
        rng = Random(841)
        c, pending = self.c, []
        c.art._start = lambda g, uri, done: pending.append((g, uri, done))
        for i in range(800):
            sid = "abca"[i % 4]
            card = c.card
            track = TrackSnapshot(title=f"{sid}{i}", track_id=rng.choice((None, "/same")),
                                  artwork_uri=f"file:///{sid}")
            c.update(sid, "Player", PlaybackState.PAUSED, track)
            c.update(sid, "Player", PlaybackState.PLAYING, track)
            c.update(sid, "Player", PlaybackState.PLAYING, track)
            self.assertEqual(c.state.active_source_id, sid)
            if pending and (len(pending) > 6 or rng.randrange(2)):
                gen, uri, callback = pending.pop(rng.randrange(len(pending)))
                callback(gen, (gen, uri))
            if c.live.artwork:
                self.assertEqual(c.live.artwork, (c._generation, track.artwork_uri))
            if card.held:
                self.assertIs(c.card, card)
                if i % 11 == 0:
                    c.toggle_hold(card)
                elif i % 4 == 0:
                    c.edit(card, "Held", "Editor", None)
                    self.assertIs(c.card.original, card.original)
                    c.reset(c.card)
                    self.assertEqual(c.card.track, card.original)
            elif i % 7 == 0:
                c.toggle_hold(c.live)
                self.assertFalse(c.card.artwork_pending)
            if not c.card.held:
                self.assertIs(c.card, c.live)

    def test_firefox_late_artist_can_omit_art_but_a_new_title_cannot_inherit_it(self):
        c = self.c
        c.art.request = Mock(side_effect=range(1, 5))
        a = TrackSnapshot(title="A", track_id="/org/mpris/MediaPlayer2/firefox",
                          artwork_uri="file:///cover", source_uri="https://example.org/")
        c.update("a", "Browser", PlaybackState.PLAYING, a)
        c.art.request.call_args.args[1](1, "cover")
        b = replace(a, artists=("Artist",), album="Album", artwork_uri=None)
        c.update("a", "Browser", PlaybackState.PLAYING, b)
        self.assertEqual(c.live.artwork, "cover")
        self.assertIsNone(c.live.track.artwork_uri)
        c.update("a", "Browser", PlaybackState.PLAYING, replace(b, title="B"))
        self.assertFalse(c.live.can_export_artwork)
        self.assertIsNone(c.live.artwork)

    def test_chromium_replacement_blocks_old_bytes_across_gaps_and_background(self):
        c = self.c
        calls = []
        c.art._start = lambda g, uri, done: calls.append((g, done))
        a = TrackSnapshot(title="Same", artists=("A",), track_id="/org/chromium/MediaPlayer2/1",
                          source_uri="https://example.org/a", artwork_uri="file:///reused")
        b = replace(a, title="B")
        old = Mock(file_digest=b"old", uri=a.artwork_uri)
        fresh = Mock(file_digest=b"fresh", uri=a.artwork_uri)

        def show(track):
            c.update("a", "Browser", PlaybackState.PLAYING, track)

        def complete(image):
            generation, callback = calls[-1]
            callback(generation, image)

        for sequence in ((replace(b, artwork_uri=None), b),
                         (replace(a, track_id="/org/chromium/MediaPlayer2/2"),),
                         (replace(a, source_uri="https://example.org/b"),),
                         (replace(a, artists=("B",)),),
                         (replace(a, track_id=None),),
                         (TrackSnapshot(), replace(a, artwork_uri=None), a),
                         (replace(b, artwork_uri="file:///intermediate"), b)):
            for background in (False, True):
                with self.subTest(sequence=sequence, background=background):
                    c.remove("a")
                    show(a)
                    complete(old)
                    self.assertIs(c.live.artwork, old)
                    if background:
                        c.update("other", "Other", PlaybackState.PLAYING, TrackSnapshot(title="Else"))
                    for track in sequence:
                        show(track)
                    if background:
                        self.assertEqual(c.live.track.title, "Else")
                        c.remove("other")
                    self.assertTrue(c.live.artwork_pending)
                    complete(old)
                    self.assertFalse(c.live.can_export_artwork or c.live.artwork_pending)
                    self.assertIsNone(c.live.capture().artwork)
                    show(replace(sequence[-1], title="Fresh"))
                    complete(fresh)
                    self.assertIs(c.live.artwork, fresh)

    def test_firefox_original_uri_returns_only_to_an_additive_refinement(self):
        c = self.c
        a = TrackSnapshot(title="Same", track_id="/org/mpris/MediaPlayer2/firefox",
                          artwork_uri="file:///cover", source_uri="https://example.org/a")
        gap = replace(a, artists=("A",), album="LP", artwork_uri=None)
        returned = replace(gap, artwork_uri=a.artwork_uri)
        cover = Mock(uri=a.artwork_uri)

        def show(track):
            c.update("a", "Firefox", PlaybackState.PLAYING, track)

        for track in (returned, replace(returned, artwork_uri="file:///new"),
                      replace(returned, source_uri="https://example.org/b"),
                      replace(returned, track_id="/new"), replace(returned, album="Other"),
                      replace(returned, artists=("B",))):
            with self.subTest(track=track):
                c.remove("a")
                show(a)
                old = c.art.generation
                c._loaded(old, cover)
                show(gap)
                show(replace(gap, duration_us=12000000))
                self.assertIs(c.live.artwork, cover)
                show(replace(track, duration_us=12000000))
                self.assertEqual(c.live.track.artwork_uri, track.artwork_uri)
                if track == returned:
                    self.assertIs(c.live.artwork, cover)
                    self.assertEqual(c.art.generation, old)
                else:
                    self.assertIsNone(c.live.artwork)
                    self.assertTrue(c.live.artwork_pending)

    def test_background_metadata_only_updates_inventory_when_needed(self):
        c = self.c
        c.changed = Mock()

        def send(number, name="Else", status=PlaybackState.PAUSED):
            c.update("b", name, status, TrackSnapshot(title=str(number)))

        send(-1)
        c.changed.assert_called_once()
        c.changed.reset_mock()
        card = c.card
        for i in range(1000):
            send(i)
        c.changed.assert_not_called()
        self.assertIs(c.card, card)
        self.assertEqual(c.state.snapshot_for("b").title, "999")
        send(1000, "Player A")
        for i in range(1000):
            send(i, "Player A")
        c.changed.assert_called_once()
        send(1002, "Player A", PlaybackState.STOPPED)
        self.assertEqual(c.changed.call_count, 2)
        self.assertIs(c.card, card)
        send(1003, "Player A", PlaybackState.PLAYING)
        self.assertEqual(c.card.track.title, "1003")
