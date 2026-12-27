"""Mutate disposable archives only. No installation or package manager state."""

import gzip
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scripts import release


class PackageChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tree = self.root / 'tree'
        self.deb = self.root / 'test.deb'
        shutil.copytree(release.ROOT / 'debian', self.root / 'debian')
        (self.root / 'debian/propan-track.substvars').write_text('misc:Depends=ed (>= 1) | sed\n')
        self.control = subprocess.check_output(
            ['dpkg-gencontrol', '-O', '-Tdebian/propan-track.substvars', '-VInstalled-Size=5'],
            cwd=self.root)

    def test_complete_control(self):
        release.check_control(self.root, self.control, 5)
        self.assertIn(b'ed (>= 1) | sed', self.control)
        for change in (self.control.replace(b'Depends:', b'Depends: extra,'),
                       self.control.replace(b'>= 4.16', b'>= 4.14'),
                       self.control.replace(b'ed (>= 1) | sed', b'ed'),
                       self.control.replace(b'Suggests:', b'Suggests: extra,'),
                       self.control.replace(b'Recommends:', b'Recommends: extra,'),
                       self.control + b'Conflicts: ed\n'):
            with self.subTest(change=change), self.assertRaises(SystemExit):
                release.check_control(self.root, change, 5)

    def test_manual(self):
        path = 'usr/share/man/man1/propan-track.1.gz'
        text = (self.root/'debian/propan-track.1').read_bytes()
        release.check_manual(self.root, {path: gzip.compress(text)})
        for payload in ({}, {path: gzip.compress(text + b"extra")}):
            with self.subTest(paths=list(payload)), self.assertRaises(SystemExit):
                release.check_manual(self.root, payload)

    def test_private_wing(self):
        name = 'usr/share/propan-track/propan_track/ui/assets/propan-wing-symbolic.svg'
        original = release.package_files(release.ROOT)[name]
        files = {name: original}
        release.check_files(files, {name: original.read_bytes()})
        for payload in ({}, {name: b'<svg/>'}):
            with self.subTest(paths=list(payload)), self.assertRaisesRegex(SystemExit, name):
                release.check_files(files, payload)

    def test_archive_headers(self):
        metadata = self.tree / 'DEBIAN'
        metadata.mkdir(parents=True)
        (metadata / 'control').write_bytes(self.control)
        path = 'usr/share/locale/de/LC_MESSAGES/propan-track.mo'
        mo = self.tree / path
        mo.parent.mkdir(parents=True)
        mo.touch()
        for directory in mo.parents:
            if directory == self.root:
                break
            directory.chmod(0o755)

        def pack():
            subprocess.run(['dpkg-deb', '--root-owner-group', '-b', self.tree, self.deb],
                           stdout=subprocess.DEVNULL, check=True)

        def payload():
            release.members(self.deb, '--fsys-tarfile', {path})

        mo.chmod(0o644)
        pack()
        payload()
        mo.chmod(0o755)
        pack()
        with self.assertRaisesRegex(SystemExit, 'Права'):
            payload()
        mo.unlink()
        pack()
        with self.assertRaisesRegex(SystemExit, 'Нет путей'):
            payload()
        (self.tree / 'extra').mkdir()
        pack()
        with self.assertRaisesRegex(SystemExit, 'Лишний'):
            payload()


class AppStreamChecks(unittest.TestCase):
    def test_metainfo_contract(self):
        xml = (release.ROOT/'data/dev.propan.Track.metainfo.xml').read_text()
        desktop = (release.ROOT/'data/dev.propan.Track.desktop').read_text()
        release.check_metainfo(xml, desktop)
        for old, new in [
            ('<id>dev.propan.Track', '<id>other'),
            ('<id>dev.propan.Track.desktop</id>', '<id>dev.propan.Track</id>'),
            ('dev.propan.Track.desktop</launchable>', 'other.desktop</launchable>'),
            ('type="desktop-id"', 'type="url"'),
            ('CC0-1.0', 'MPL-2.0'),
            ('MPL-2.0', 'CC0-1.0'),
            ('<summary xml:lang="ru"', '<summary xml:lang="fr"'),
            ('<p xml:lang="es"', '<p xml:lang="de"'),
            ('<name>PropanVibe</name>', '<name>Propan</name>'),
            ('https://github.com/PropanVibe/propan-track', 'https://wrong.invalid'),
            ('type="vcs-browser"', 'type="homepage"'),
            ('type="oars-1.1"', 'type="oars-1.0"'),
            ('id="social-info"', 'id="social-chat"'),
        ]:
            with self.subTest(old=old):
                changed = xml.replace(old, new, 1)
                self.assertNotEqual(changed, xml)
                with self.assertRaisesRegex(SystemExit, 'MetaInfo'):
                    release.check_metainfo(changed, desktop)

    def test_distribution_identity(self):
        repo = "https://github.com/PropanVibe/propan-track"
        control = (release.ROOT / "debian/control").read_text().splitlines()
        for name, address in (("Homepage", repo), ("Vcs-Browser", repo), ("Vcs-Git", repo + ".git")):
            self.assertEqual([line for line in control if line.startswith(name + ":")],
                             [f"{name}: {address}"])
        notices = (release.ROOT / "debian/copyright").read_text()
        self.assertIn("Source: " + repo + "\n", notices)
        wing = "Files: propan_track/ui/assets/propan-wing-symbolic.svg\n"
        self.assertEqual(notices.count(wing), 1)
        terms = notices.split(wing)[1].split("License: PropanVibe-Wing\n", 1)[1].splitlines()
        self.assertTrue(all(line.startswith(" ") for line in terms))
        policy = "\n".join("" if line == " ." else line[1:] for line in terms) + "\n"
        self.assertEqual(policy, (release.ROOT / "BRANDING.md").read_text())
        for name in ("README.md", "README.ru.md"):
            self.assertIn("](" + repo + ")", (release.ROOT / name).read_text())

    def test_desktop_keywords(self):
        desktop = (release.ROOT/'data/dev.propan.Track.desktop').read_text()
        for suffix in ('', '[ru]', '[de]', '[es]', '[fr]'):
            key = f'Keywords{suffix}='
            values = [s[len(key):] for s in desktop.splitlines() if s.startswith(key)]
            self.assertEqual(len(values), 1)
            self.assertTrue(values[0].endswith(';'))
            words = values[0][:-1].casefold().split(';')
            self.assertTrue(all(words))
            self.assertEqual(len(words), len(set(words)))
