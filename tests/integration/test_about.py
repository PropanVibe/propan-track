"""Only project constants can supply the optional About destinations."""

import unittest

from propan_track.ui import dialogs


class ProjectLinks(unittest.TestCase):
    def test_release_defaults(self):
        self.assertEqual(dialogs.SOURCE_URL, "https://github.com/PropanVibe/propan-track")
        self.assertTrue(dialogs._valid_project_url(dialogs.SOURCE_URL))
        self.assertEqual(dialogs.SUPPORT_URL, "")

    def test_https_only(self):
        for value in ("https://code.invalid", "HTTPS://support.invalid:443/a%20b?q=1#part"):
            self.assertTrue(dialogs._valid_project_url(value), value)
        for value in (None, 1, "", " ", "project.invalid", "//code.invalid",
                      "http://code.invalid", "file:///tmp", "javascript:alert(1)",
                      "https:", "https:///path", "https://@code.invalid", "https://a:b@code.invalid",
                      "https://[", "https://a..b", "https://a:bad", "https://a:99999",
                      "https://a:/path", "https://a\\b", "https://a/a b", "https://a/%xy",
                      "https://a\n", "https://\x00", "https://\ud800"):
            with self.subTest(value=value):
                self.assertFalse(dialogs._valid_project_url(value))
