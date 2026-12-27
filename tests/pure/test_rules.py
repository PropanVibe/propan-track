"""Application use cases with simple fake collaborators, without GI or a bus."""

import ast
from dataclasses import replace
import sys
import unittest
import weakref
from unittest.mock import Mock

from propan_track.core.cards import Card
from propan_track.core.models import PlaybackState as P, TrackSnapshot as T
from propan_track.rules.export import ExportState, PreparedExport
from propan_track.localization import filename
from propan_track.rules.session import PresentedFrames, SessionPublication
from propan_track.rules.shortcut import Conflict, DraftKind, Reason, ShortcutEdit, ShortcutError, Status
from scripts.architecture import violations


class Boundary(unittest.TestCase):
    def test_absolute_and_relative_dependencies(self):
        for module in ('propan_track.core.state', 'propan_track.rules.session', 'propan_track.application'):
            for source in ('import gi', 'from gi.repository import Gtk',
                           'from propan_track.ui import window', 'from propan_track.services import artwork'):
                self.assertTrue(violations(ast.parse(source), module), (module, source))
        for source in ('from .. import services', 'from ..ui.window import MainWindow',
                       'from ..application import ApplicationController',
                       'from propan_track import application', 'from .. import rules'):
            self.assertTrue(violations(ast.parse(source), 'propan_track.core.state'), source)
        self.assertTrue(violations(ast.parse('from .services import mpris'), 'propan_track.application'))
        self.assertFalse(violations(ast.parse('from ..core import cards'), 'propan_track.rules.session'))

    def test_services_cannot_depend_on_ui(self):
        for module in ('propan_track.services.artwork', 'propan_track.services.sub.adapter'):
            for source in ('import propan_track.ui as view', 'from propan_track import ui',
                           'from propan_track.ui.card import Spread'):
                self.assertTrue(violations(ast.parse(source), module), (module, source))
        module = 'propan_track.services.shortcut'
        for source in ('from .. import ui', 'from ..ui import dialogs'):
            self.assertTrue(violations(ast.parse(source), module))
        for source in ('from gi.repository import Gtk', 'from ..rules import shortcut'):
            self.assertFalse(violations(ast.parse(source), module))

    def test_rules_and_controller_import_without_native_adapters(self):
        # Discovery has already imported some modules. Inspect their actual
        # transitive imports in a fresh interpreter, with native imports blocked.
        import subprocess
        source = '''import sys, importlib.abc
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, *args):
        if fullname == 'gi' or fullname.startswith(('propan_track.services', 'propan_track.ui')):
            raise AssertionError(fullname)
sys.meta_path.insert(0, Block())
from propan_track.application import ApplicationController
from propan_track.rules import session, shortcut, export
from tests.fakes import Artwork, Media
c = ApplicationController(Artwork(), Media())
c.start()
c.shutdown()
'''
        result = subprocess.run([sys.executable, '-ESB', '-c', source], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class Publication(unittest.TestCase):
    def test_only_completed_presentation_can_replace_the_visible_snapshot(self):
        a, b = Card(T(title='A')), Card(T(title='B'))
        frames = PresentedFrames()
        frames.reset(a)
        frames.painted(10, b)
        frames.confirm({})
        self.assertIs(frames.visible, a)
        self.assertFalse(frames.equivalent(b))
        frames.confirm({10: 2000})
        self.assertIs(frames.visible, b)
        self.assertTrue(frames.equivalent(b))
        frames.painted(11, a)
        frames.confirm({11: 3000, 10: 2000})
        frames.confirm({10: 2000})
        self.assertIs(frames.visible, a)

    def test_release_completed_frames_but_keep_visible_and_pending_snapshots(self):
        frames = PresentedFrames()
        first = Card(T(title='A'))
        old = weakref.ref(first)
        frames.painted(10, first)
        del first
        frames.painted(11, Card(T(title='B')))
        frames.painted(12, Card(T(title='C')))
        frames.confirm({10: 100})
        self.assertIs(frames.visible, old())
        self.assertEqual(frames.visible.track.title, 'A')

        # A later frame can complete while an earlier one lacks feedback.
        frames.confirm({12: 300})
        self.assertIsNone(old())
        self.assertEqual(frames.visible.track.title, 'C')
        self.assertIn(11, [number for number, _ in frames.frames])
        frames.confirm({11: 200, 12: 300})
        self.assertEqual((frames.frame, frames.time), (12, 300))
        self.assertEqual(frames.visible.track.title, 'C')
        self.assertFalse(frames.frames)

    def test_invisible_refinements_and_bounded_native_pipeline(self):
        a = Card(T(title='A'))
        frames = PresentedFrames()
        frames.reset(a)
        self.assertTrue(frames.equivalent(replace(a, track=replace(a.track, source_uri='https://example.org/a'))))
        for i in range(30):
            frames.painted(i, a)
        self.assertEqual(len(frames.frames), 8)

    def test_high_contrast_tone_and_empty_album_do_not_need_surface_damage(self):
        frames = PresentedFrames()
        a = Card(T(title='A'), disc_tone=(.1, .2))
        frames.reset(a)
        b = replace(a, disc_tone=(.4, .5))
        self.assertFalse(frames.equivalent(b))
        self.assertTrue(frames.equivalent(b, decorated=False))
        art = Mock(tone=a.tone)
        b = replace(a, artwork=art)
        self.assertFalse(frames.equivalent(b, decorated=False))
        self.assertTrue(frames.equivalent(b, decorated=False, artwork_visible=False))
        frames.reset(Card())
        self.assertTrue(frames.equivalent(Card(T(album='Arrived before the title'))))

    def test_visible_projection_and_distinct_actions(self):
        track = T(title="Song", artists=("A",), album="LP", duration_us=12000000,
                  source_id="one", source_name="Same", track_id="/old", source_uri="https://one.example")
        card = Card(track)
        frames = PresentedFrames()
        frames.reset(card)
        refined = replace(track, artists=("A", "A"), duration_us=18000000, source_id="two",
                          track_id="/new", source_uri="https://two.example")
        self.assertEqual(track.display_lines, ("A", "Song", "LP"))
        other = replace(card, track=refined, artwork_pending=True)
        self.assertTrue(frames.equivalent(other))
        self.assertNotEqual(card.text_key, other.text_key)
        self.assertNotEqual(card.image_key, other.image_key)
        self.assertFalse(frames.equivalent(replace(other, track=replace(refined, album="Song"))))

    def test_browser_removing_art_before_replacing_it_shares_one_deadline(self):
        policy = SessionPublication()
        shown = Card(T(title="A", source_id="a"), P.PLAYING, artwork=Mock())
        next_card = Card(T(title="B", source_id="a"), P.PLAYING)
        self.assertEqual(policy.delay(shown, next_card, 0), 120)
        self.assertEqual(policy.delay(shown, replace(next_card, artwork_pending=True), 10), 110)
        self.assertEqual(policy.delay(shown, replace(next_card, artwork=Mock()), 120), 0)

    def test_burst_samples_latest_at_fixed_deadline(self):
        shown = Card(T(title='Утро', source_id='browser'), P.PLAYING)
        policy = SessionPublication()
        self.assertEqual(policy.delay(shown, replace(shown, status=P.PAUSED), 10), 120)
        self.assertEqual(policy.delay(shown, Card(status=P.PLAYING), 25), 105)
        temp = Card(T(title='YouTube'), P.PLAYING, artwork_pending=True)
        self.assertEqual(policy.delay(shown, temp, 50), 80)
        final = Card(T(title='Вечер'), P.PLAYING)
        self.assertEqual(policy.delay(shown, final, 129), 1)
        self.assertEqual(policy.delay(shown, final, 130), 0)
        self.assertEqual(policy.delay(shown, final, 250), 0)

    def test_incomplete_start_has_a_bound_and_different_title_supersedes(self):
        policy = SessionPublication()
        empty = Card()
        start = Card(T(title='Утро'), P.STOPPED)
        self.assertEqual(policy.delay(empty, start, 0), 420)
        ready = replace(start, track=replace(start.track, artists=('Маяк',)), status=P.PLAYING)
        self.assertEqual(policy.delay(empty, ready, 300), 120)
        self.assertEqual(policy.delay(empty, ready, 420), 0)
        policy.cancel()
        policy.delay(empty, start, 1000)
        self.assertEqual(policy.delay(empty, replace(ready, track=T(title='Другой')), 1020), 0)

    def test_interaction_and_hold_bypass_wait_and_cancel_pending(self):
        shown = Card(T(title='A'), P.PLAYING)
        pending = replace(shown, status=P.PAUSED)
        for active, card in ((False, pending), (True, replace(pending, original=pending.track))):
            policy = SessionPublication()
            policy.delay(shown, pending, 0)
            self.assertEqual(policy.delay(shown, card, 20, active=active), 0)
            self.assertIsNone(policy.deadline)

    def test_stopped_titles_share_one_start_deadline(self):
        policy = SessionPublication()
        empty = Card()
        policy.delay(empty, Card(T(title='A'), P.STOPPED), 0)
        self.assertEqual(policy.delay(empty, Card(T(title='B'), P.STOPPED), 200), 220)
        self.assertEqual(policy.delay(empty, Card(T(title='C'), P.STOPPED), 410), 10)
        self.assertEqual(policy.deadline, 420)

    def test_first_incomplete_title_replaces_empty_state_grace(self):
        policy = SessionPublication()
        empty = Card()
        self.assertEqual(policy.delay(empty, replace(empty, status=P.PLAYING), 0), 120)
        self.assertEqual(policy.delay(empty, Card(T(title='A'), P.STOPPED), 20), 420)
        self.assertEqual(policy.deadline, 440)


class ShortcutDraft(unittest.TestCase):
    def setUp(self):
        self.adapter = Mock()
        self.adapter.read.return_value = Status('<Control><Alt>m', listed=True)
        self.adapter.normalize.side_effect = lambda value: value
        self.adapter.scan.return_value = None
        self.edit = ShortcutEdit()
        self.edit.check(self.adapter)

    def test_invalid_disable_cancel_and_apply_are_distinct(self):
        for commit in (False, True):
            edit = ShortcutEdit()
            edit.check(self.adapter)
            edit.invalid(Reason.ADD_MODIFIER)
            self.assertTrue(edit.can_disable)
            self.assertFalse(edit.check(self.adapter).allowed)
            edit.disable()
            self.assertEqual(edit.draft.kind, DraftKind.DISABLE)
            self.assertTrue(edit.check(self.adapter).allowed)
            self.adapter.change.assert_not_called()
            if commit:
                self.assertTrue(edit.commit(self.adapter)[0])
                self.adapter.change.assert_called_once_with(self.adapter.read.return_value, '')

    def test_unknown_read_blocks_write_preserves_draft_and_recovers(self):
        self.edit.replace('<Control><Alt>j')
        self.adapter.read.side_effect = ShortcutError(Reason.INCOMPLETE)
        self.assertFalse(self.edit.check(self.adapter).allowed)
        self.assertFalse(self.edit.stale or self.edit.can_disable)
        self.assertFalse(self.edit.commit(self.adapter)[0])
        self.adapter.change.assert_not_called()
        self.adapter.read.side_effect = None
        self.assertTrue(self.edit.check(self.adapter).allowed)
        self.assertEqual(self.edit.draft.binding, '<Control><Alt>j')
        self.assertTrue(self.edit.can_disable)

    def test_first_read_failure_is_not_an_original_setting(self):
        edit = ShortcutEdit()
        self.adapter.read.side_effect = ShortcutError(Reason.INCOMPLETE)
        self.assertFalse(edit.check(self.adapter).allowed)
        self.assertIsNone(edit.original)
        edit.replace('<Control><Alt>j')
        self.adapter.read.side_effect = None
        self.assertTrue(edit.check(self.adapter).allowed)
        self.assertEqual(edit.original.binding, '<Control><Alt>m')
        self.assertEqual(edit.draft.binding, '<Control><Alt>j')
        self.assertFalse(edit.stale)

    def test_successful_external_change_cannot_be_overwritten(self):
        self.edit.replace('<Control><Alt>j')
        self.adapter.read.return_value = Status('<Control><Alt>k', listed=True)
        self.assertEqual(self.edit.check(self.adapter).reason, Reason.STALE)
        self.assertFalse(self.edit.commit(self.adapter)[0])
        self.adapter.change.assert_not_called()

    def test_revoked_capture_can_preserve_visible_draft_without_accepting_it(self):
        self.edit.replace('<Control><Alt>j')
        self.edit.invalid(Reason.DENIED, preserve=True)
        self.assertEqual(self.edit.draft.binding, '<Control><Alt>j')
        self.assertFalse(self.edit.check(self.adapter).allowed)
        self.assertTrue(self.edit.can_disable)
        self.assertFalse(self.edit.commit(self.adapter)[0])
        self.adapter.change.assert_not_called()

    def test_availability_recovers_and_owned_removal_survives_missing_launcher(self):
        self.adapter.read.return_value = Status('<Control><Alt>m', Reason.LAUNCHER, True)
        self.edit.check(self.adapter)
        self.assertFalse(self.edit.stale)
        self.edit.disable()
        self.assertTrue(self.edit.commit(self.adapter)[0])

    def test_external_owned_record_and_uncertain_rollback_stay_guarded(self):
        self.edit.replace('<Control><Alt>j')
        self.adapter.change.side_effect = ShortcutError(Reason.UNCERTAIN)
        success, verdict = self.edit.commit(self.adapter)
        self.assertFalse(success)
        self.assertEqual(verdict.reason, Reason.UNCERTAIN)
        self.assertTrue(self.edit.locked)
        self.assertFalse(self.edit.can_disable or self.edit.commit(self.adapter)[0])
        self.assertEqual(self.edit.draft.binding, '<Control><Alt>j')

    def test_duplicate_checks_coalesce_but_apply_authoritatively_scans(self):
        self.edit.replace('<Control><Alt>j')
        self.adapter.scan.reset_mock()
        for _ in range(4):
            self.assertTrue(self.edit.check(self.adapter).allowed)
        self.assertEqual(self.adapter.scan.call_count, 1)
        self.adapter.scan.return_value = Conflict('<Control><Alt>j', 'custom', 'Другой')
        success, verdict = self.edit.commit(self.adapter)
        self.assertFalse(success)
        self.assertEqual((verdict.reason, verdict.context), (Reason.CONFLICT, 'Другой'))
        self.adapter.change.assert_not_called()


class Export(unittest.TestCase):
    def test_suffix_needs_new_consent_and_cancellation_writes_nothing(self):
        writer = Mock()
        op = PreparedExport(b'prepared', 'track.png')
        self.assertFalse(op.select('/tmp/track', 'track'))
        self.assertEqual((op.name, op.state), ('track.png', ExportState.CONFIRMING))
        op.write(writer, Mock())
        op.cancel()
        self.assertFalse(op.select('/tmp/track.png', 'track.png'))
        writer.write.assert_not_called()

    def test_failure_and_retry_use_same_prepared_bytes_and_new_destination(self):
        writer = Mock()
        png = b'already rendered'
        done = Mock()
        op = PreparedExport(png, 'track.png')
        self.assertTrue(op.select('first', 'Track.PNG'))
        op.write(writer, done)
        writer.write.call_args.args[2](False)
        self.assertEqual(op.state, ExportState.RETRY)
        self.assertTrue(op.select('second', 'next.png'))
        op.write(writer, done)
        self.assertIs(writer.write.call_args.args[1], png)
        writer.write.call_args.args[2](True)
        self.assertEqual(op.state, ExportState.COMPLETE)
        done.assert_called_with(True, 'second')

    def test_suggested_filename_drops_direction_overrides_only(self):
        track = T(title="صوت \u202eexe\u2069 🎧")
        self.assertEqual(filename(track), "صوت exe 🎧.png")
        self.assertEqual(filename(track, artwork=True), "Обложка — صوت exe 🎧.png")
        self.assertIn("\u202e", track.combined_display)

    def test_filename_is_bounded_and_keeps_display_projection(self):
        self.assertEqual(filename(T()), 'Карточка.png')
        self.assertEqual(filename(T(title='A/B', artists=('A',))), 'A — A_B.png')
        self.assertEqual(filename(T(title='A/B'), artwork=True), 'Обложка — A_B.png')
        self.assertLessEqual(len(filename(T(title='Я' * 300), artwork=True).encode()), 184)
        name = filename(T(title='Я' * 300))
        self.assertLessEqual(len(name.encode()), 184)
        self.assertTrue(name.endswith('.png'))

    def test_submission_failure_late_callback_and_consumer_error(self):
        writer, finished = Mock(), Mock()
        writer.write.side_effect = RuntimeError("submission")
        op = PreparedExport(b'png', 'a.png')
        op.select("first", "a.png")
        with self.assertRaisesRegex(RuntimeError, "submission"):
            op.write(writer, finished)
        previous = writer.write.call_args.args[2]
        self.assertEqual(op.state, ExportState.RETRY)
        finished.assert_called_once_with(False, "first")
        op.select("second", "b.png")
        writer.write.side_effect = None
        op.write(writer, finished)
        previous(True)
        self.assertEqual(op.state, ExportState.WRITING)
        finished.side_effect = ValueError("consumer")
        with self.assertRaisesRegex(ValueError, "consumer"):
            writer.write.call_args.args[2](True)
        self.assertEqual(op.state, ExportState.COMPLETE)
        self.assertEqual(finished.call_count, 2)

    def test_cancel_while_writing_ignores_late_completion(self):
        writer, finished = Mock(), Mock()
        op = PreparedExport(b'png', 'a.png')
        op.select("first", "a.png")
        op.write(writer, finished)
        op.cancel()
        writer.write.call_args.args[2](True)
        self.assertEqual(op.state, ExportState.CANCELLED)
        finished.assert_not_called()
