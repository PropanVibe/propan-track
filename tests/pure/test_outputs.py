"""Ordering of real clipboard/save intents with deliberately delayed encoding."""

from dataclasses import replace
import unittest
from unittest.mock import Mock

from propan_track.core.cards import ArtworkKey, Card, CardOutputs, DISC_TONES, NEUTRAL
from propan_track.core.models import TrackSnapshot
from propan_track.core.search import copy_formats


class Delayed:
    def __init__(self):
        self.jobs = []

    def key_for(self, card):
        return card.image_key

    def prepare(self, key, callback):
        self.jobs.append(("art" if isinstance(key, ArtworkKey) else key[0].title, callback))

    def complete(self):
        name, callback = self.jobs.pop(0)
        callback(name)


class TestOutputs(unittest.TestCase):
    def setUp(self):
        self.encoder = Delayed()
        self.jobs = CardOutputs(self.encoder)
        self.a = Card(TrackSnapshot(title="A"))
        self.b = Card(TrackSnapshot(title="B"))
        self.clipboard = []
        self.files = []

    def test_capture_finishes_pending_fallback_without_changing_live_card(self):
        live = Card(TrackSnapshot(title="Трек", artwork_uri="file:///pending"), artwork_pending=True)
        live = replace(live, disc_tone=DISC_TONES[0])
        captured = live.capture()
        self.assertTrue(live.artwork_pending)
        self.assertFalse(captured.artwork_pending)
        self.assertIs(captured.capture(), captured)
        self.assertEqual(captured.image_key, (live.track, None, live.tone))
        self.assertEqual(captured.tone, DISC_TONES[0])
        other = replace(captured, disc_tone=DISC_TONES[1])
        self.assertNotEqual(captured.image_key, other.image_key)
        self.assertEqual(captured.text_key, other.text_key)

    def test_late_art_changes_image_identity_only(self):
        track = TrackSnapshot(title="A", artwork_uri="file:///a")
        early = Card(track)
        late = Card(track, artwork=Mock(tone=NEUTRAL))
        self.assertEqual(self.a.text_key, late.text_key)
        self.assertNotEqual(early.image_key, late.image_key)
        self.assertNotEqual(early.text_key, Card(TrackSnapshot(title="A", source_id="other")).text_key)
        self.jobs.request(early, False, self.clipboard.append)
        self.jobs.request(late, True, self.files.append)
        self.encoder.complete()
        self.assertTrue(self.jobs.pending)
        self.assertEqual(self.clipboard, ["A"])
        self.assertFalse(self.files)
        self.encoder.complete()
        self.assertFalse(self.jobs.pending)
        self.assertEqual(self.files, ["A"])

    def test_copy_then_save_uses_one_output_for_both(self):
        for _ in range(5):
            self.jobs.request(self.a, False, self.clipboard.append)
            self.jobs.request(self.a, True, self.files.append)
        self.encoder.complete()
        self.assertEqual(self.files, ["A"])
        self.assertEqual(self.clipboard, ["A"])
        self.assertFalse(self.encoder.jobs)

    def test_duplicate_completion_cannot_claim_next_copy_with_same_key(self):
        self.jobs.request(self.a, False, self.clipboard.append)
        first = self.encoder.jobs[0][1]
        self.encoder.complete()
        self.jobs.request(self.a, False, self.clipboard.append)
        first("stale")
        self.assertEqual(self.clipboard, ["A"])
        self.assertTrue(self.jobs.pending)
        self.encoder.complete()
        self.assertEqual(self.clipboard, ["A", "A"])
        self.assertFalse(self.jobs.pending)

    def test_newer_text_wins_but_save_survives(self):
        self.jobs.request(self.a, False, self.clipboard.append)
        self.jobs.request(self.a, True, self.files.append)
        self.jobs.cancel_copy()
        self.clipboard.append("text")
        self.encoder.complete()
        self.assertEqual(self.clipboard, ["text"])
        self.assertEqual(self.files, ["A"])

    def test_newer_image_replaces_only_clipboard(self):
        self.jobs.request(self.a, True, self.files.append)
        self.jobs.request(self.b, True, self.files.append)
        self.jobs.request(self.a, False, self.clipboard.append)
        self.jobs.request(self.b, False, self.clipboard.append)
        self.encoder.complete()
        self.encoder.complete()
        self.assertEqual(self.files, ["A"])
        self.assertEqual(self.clipboard, ["B"])

    def test_artwork_and_card_have_independent_keys_and_shared_copy_order(self):
        card = replace(self.a, artwork=Mock(tone=NEUTRAL))
        for invalid in (self.a, replace(self.a, artwork_pending=True)):
            self.jobs.request(invalid, False, self.clipboard.append, artwork=True)
            self.assertFalse(self.jobs.pending or self.encoder.jobs)
        for art in (True, False):
            self.jobs.request(card, False, self.clipboard.append, artwork=art)
            self.jobs.request(card, True, self.files.append, artwork=art)
            self.jobs.request(card, False, self.clipboard.append, artwork=not art)
            self.encoder.complete()
            self.assertEqual(len(self.files), len(self.clipboard)+1)
            self.encoder.complete()
        self.assertEqual(self.files, ["art", "A"])
        self.assertEqual(self.clipboard, ["A", "art"])

    def test_close_while_pending(self):
        self.jobs.request(self.a, False, self.clipboard.append)
        self.jobs.request(self.b, True, self.files.append)
        self.jobs.close()
        self.encoder.complete()
        self.assertFalse(self.files or self.clipboard or self.encoder.jobs)

    def test_alternatives_are_distinct_from_default_and_each_other(self):
        self.assertEqual(copy_formats(self.a.track), {})
        track = TrackSnapshot(title="Test Signals", artists=("Sample - Topic",),
                              source_uri="https://example.org/song")
        self.assertEqual(copy_formats(track), {
            "copy_link": "https://example.org/song",
            "text_with_link": "Sample - Topic — Test Signals\nhttps://example.org/song",
        })

    def test_consumer_failure_preserves_shared_and_independent_save(self):
        for card in self.a, self.b:
            self.jobs.request(self.a, False, Mock(side_effect=OSError("clipboard")))
            self.jobs.request(card, True, self.files.append)
            with self.assertRaisesRegex(OSError, "clipboard"):
                self.encoder.complete()
            if card is self.b:
                self.encoder.complete()
            self.assertIsNone(self.jobs.running)
            self.assertFalse(self.jobs.pending)
        self.assertEqual(self.files, ["A", "B"])

    def test_reentrant_copy_and_late_completion_after_save_failure(self):
        def failed(_):
            self.jobs.request(self.b, False, self.clipboard.append)
            raise ValueError("chooser")

        self.jobs.request(self.a, True, failed)
        previous = self.encoder.jobs[0][1]
        with self.assertRaisesRegex(ValueError, "chooser"):
            self.encoder.complete()
        previous("stale")
        self.assertTrue(self.jobs.pending)
        self.encoder.complete()
        self.assertEqual(self.clipboard, ["B"])

    def test_synchronous_prepare_failure_and_cached_consumer_failure(self):
        prepare = self.encoder.prepare
        self.encoder.prepare = Mock(side_effect=RuntimeError("submission"))
        with self.assertRaisesRegex(RuntimeError, "submission"):
            self.jobs.request(self.a, True, self.files.append)
        self.assertEqual(self.files, [None])
        self.encoder.prepare = lambda _, done: done("cached")
        consumer = Mock(side_effect=ValueError("consumer"))
        with self.assertRaisesRegex(ValueError, "consumer"):
            self.jobs.request(self.a, False, consumer)
        consumer.assert_called_once_with("cached")
        self.encoder.prepare = prepare
        self.jobs.request(self.b, False, self.clipboard.append)
        self.encoder.complete()
        self.assertEqual(self.clipboard, ["B"])

    def test_failed_capture_still_supersedes_copy_without_losing_save(self):
        self.jobs.request(self.a, False, self.clipboard.append)
        self.jobs.request(self.a, True, self.files.append)
        self.encoder.key_for = Mock(side_effect=RuntimeError("settings"))
        with self.assertRaisesRegex(RuntimeError, "settings"):
            self.jobs.request(self.b, False, self.clipboard.append)
        self.encoder.complete()
        self.assertEqual(self.clipboard, [None])
        self.assertEqual(self.files, ["A"])
