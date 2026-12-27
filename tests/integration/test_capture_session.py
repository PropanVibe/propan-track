"""Compositor request lifecycle; these are not keyboard delivery tests."""

import unittest
from unittest.mock import Mock, patch

from propan_track.ui.shortcut import CaptureSession


class Surface:
    def __init__(self):
        self.inhibited = False
        self.restores = self.requests = 0
        self.callback = None

    def connect(self, signal, callback):
        self.callback = callback
        return 1

    def disconnect(self, handler):
        self.callback = None

    def get_property(self, name):
        return self.inhibited

    def inhibit_system_shortcuts(self, event):
        self.requests += 1

    def restore_system_shortcuts(self):
        self.restores += 1
        self.grant(False)

    def grant(self, value):
        self.inhibited = value
        if self.callback:
            self.callback()


class Inhibition(unittest.TestCase):
    def setUp(self):
        self.timers = patch('propan_track.ui.shortcut.GLib.timeout_add', return_value=1)
        self.removes = patch('propan_track.ui.shortcut.GLib.source_remove')
        self.timers.start()
        self.removes.start()
        self.addCleanup(self.timers.stop)
        self.addCleanup(self.removes.stop)
        self.surface, self.changed = Surface(), Mock()
        self.session = CaptureSession(self.surface, self.changed)
        self.addCleanup(self.session.close)

    def test_request_is_not_grant_and_timeout_reports_unavailable(self):
        self.session.begin()
        self.assertFalse(self.session.granted)
        self.session._timeout()
        self.changed.assert_called_with(False, True)
        self.surface.grant(True)
        self.assertTrue(self.session.granted)
        self.changed.assert_called_with(True, False)

    def test_revocation_and_deliberate_reentry(self):
        self.session.begin()
        self.surface.grant(True)
        self.surface.grant(False)
        self.changed.assert_called_with(False, True)
        self.assertFalse(self.session.granted)
        self.session.begin()
        self.assertEqual(self.surface.requests, 1)
        self.session.begin(retry=True)
        self.assertEqual(self.surface.requests, 2)
        self.surface.grant(True)
        self.session.begin(retry=True)
        self.assertEqual(self.surface.requests, 2)

    def test_timeout_only_retries_after_explicit_click(self):
        self.session.begin()
        self.session._timeout()
        self.session.begin()
        self.assertEqual(self.surface.requests, 1)
        self.session.begin(retry=True)
        self.assertEqual(self.surface.requests, 2)

    def test_exception_releases_request(self):
        with patch.object(self.surface, 'inhibit_system_shortcuts', side_effect=TypeError):
            self.session.begin()
        self.assertFalse(self.session.active)
        self.assertFalse(self.session.granted)
        self.assertGreater(self.surface.restores, 0)
        self.changed.assert_called_with(False, True)

    def test_every_departure_restores_and_late_grant_is_released(self):
        for granted in (False, True):
            with self.subTest(granted=granted):
                self.session.begin()
                self.surface.grant(granted)
                self.session.end()
                self.assertFalse(self.surface.inhibited)
                self.surface.grant(True)
                self.assertFalse(self.surface.inhibited)
                self.assertFalse(self.session.active)
        self.session.close()
        self.assertIsNone(self.surface.callback)
        # Cleanup is intentionally repeated, as close/unmap can both run.
        self.session.handler = 0
