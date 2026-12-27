"""Exercise real desktop validation and Gio in an isolated user profile."""

from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from propan_track import APP_ID, __version__
from scripts import launcher

ROOT = Path(__file__).resolve().parents[2]
NAME = APP_ID + ".desktop"


class Launcher(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = home = Path(tmp.name)
        self.project = root = home / 'Музыка 100% $ Track'
        for folder in ('scripts', 'data', 'propan_track'):
            shutil.copytree(ROOT / folder, root / folder, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy2(ROOT / 'Launch', root)
        (root / '.git').mkdir()
        (root / '.git/HEAD').write_text('ref: refs/heads/main\n')
        self.env = dict(GIO_USE_VFS='local', HOME=tmp.name, XDG_DATA_HOME=str(home/'data'),
                        XDG_DATA_DIRS=str(home/'system'), XDG_STATE_HOME=str(home/'state'),
                        PATH=f'{home}:/usr/bin', LANG='C.UTF-8', PYTHONPATH=tmp.name,
                        DBUS_SESSION_BUS_ADDRESS=os.environ.get('DBUS_SESSION_BUS_ADDRESS', 'disabled:'))
        self.target = home/'data/applications'/NAME
        self.target.parent.mkdir(parents=True)
        self.backup = home/'state'/APP_ID/'launcher.json'
        self.template = root/'data'/NAME
        system = home/'system/applications'/NAME
        system.parent.mkdir(parents=True)
        shutil.copyfile(self.template, system)
        self.stub('propan-track')
        self.stub('python3')
        (home/'propan_track.py').write_text('raise RuntimeError')

    def stub(self, name):
        path = self.home/name
        path.write_text('#!/bin/sh\nexit 42\n')
        path.chmod(0o755)

    def call(self, action, ok=True):
        program = 'Launch' if action.startswith('--') else 'scripts/launcher.py'
        result = subprocess.run([self.project/program, action], env=self.env,
                                cwd=self.home, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, result)
        return result.stdout

    def test_read_only_and_isolation(self):
        self.assertIn('package', self.call('status'))
        self.assertEqual(self.call('--version').strip(), __version__)
        out = self.call('--diagnose-launch')
        for word in ('/usr/bin/python3', str(self.project), APP_ID, 'mode=source', __version__):
            self.assertIn(word, out)
        self.assertFalse(self.target.exists())
        self.assertFalse((self.home/'state').exists())

    def test_first_repeat_package_and_rollback(self):
        self.assertIn('source', self.call('activate'))
        data = self.target.read_text()
        self.assertIn('100%%', data.split('Exec=')[1].splitlines()[0])
        self.assertIn('Icon='+str(self.project), data)
        inode = self.target.stat().st_ino
        self.call('activate')
        self.assertEqual(self.target.stat().st_ino, inode)
        self.assertIn('package', self.call('rollback'))
        self.assertFalse(self.target.exists())
        self.call('activate')
        self.assertIn('package', self.call('package'))
        self.call('rollback')
        self.assertEqual(self.target.read_text(), data)

    def test_gio_exec_path(self):
        # The test script captures the path that Gio actually expanded.
        run = self.project/'scripts/run.sh'
        run.write_text('#!/bin/sh\nprintf "%s" "$0" > "$HOME/result"\n')
        self.call('activate')
        subprocess.run(['/usr/bin/python3', '-IB', '-c',
                        f'from gi.repository import Gio; Gio.DesktopAppInfo.new("{NAME}").launch([], None)'],
                       cwd=self.home, env=self.env, check=True)
        result = self.home/'result'
        for _ in range(100):
            if result.exists() and result.stat().st_size:
                break
            time.sleep(.02)
        self.assertEqual(result.read_text(), str(run))

    def test_rollback_refuses_external_edits(self):
        self.call('activate')
        self.target.write_text('unrelated')
        self.call('rollback', False)
        self.assertEqual(self.target.read_text(), 'unrelated')

    def files(self):
        return [(p.read_bytes(), p.stat().st_mode) if p.exists() else None
                for p in (self.target, self.backup)]

    def test_rollback_refuses_missing_source(self):
        self.call('activate')
        self.call('package')
        before = self.files()
        self.project = self.project.rename(self.home/'moved')
        self.call('rollback', False)
        self.assertEqual(self.files(), before)

    def test_rollback_refuses_linked_worktree(self):
        self.legacy()
        git = self.home/'Stage 4/.git'
        git.rename(git.with_name('metadata'))
        git.write_text('gitdir: metadata\n')
        self.call('activate')
        before = self.files()
        self.call('rollback', False)
        self.assertEqual(self.files(), before)

    def test_rollback_without_package(self):
        (self.home/'system/applications'/NAME).unlink()
        self.call('activate')
        self.assertIn('Ярлык не найден', self.call('rollback'))
        self.assertFalse(self.target.exists())

    # Inject faults only in-process. Normal operations use the real CLI and Gio.
    def failed_change(self, action, error, message):
        self.backup.parent.mkdir(parents=True, exist_ok=True)
        before = self.files()
        # GLib caches XDG_DATA_DIRS process-wide, including the GSettings schemas.
        with (patch.dict(os.environ, HOME=str(self.home), PATH=self.env['PATH']),
              patch.multiple(launcher, ROOT=self.project, TARGET=self.target, BACKUP=self.backup),
              patch.object(launcher.GLib, 'get_system_data_dirs', return_value=[self.home/'system']),
              self.assertRaisesRegex(error, message)):
            launcher.change(action)
        self.assertEqual(self.files(), before)

    def test_injected_first_activation_rejection(self):
        with patch.object(launcher.Gio.DesktopAppInfo, 'new', return_value=None):
            self.failed_change('activate', ValueError, 'Gio')

    def test_injected_gio_rejection_preserves_rollback(self):
        old = self.legacy()
        self.call('activate')
        self.backup.chmod(0o640)

        def reject(name):
            self.assertEqual(name, NAME)
            self.assertFalse(self.target.exists())
            return None

        with patch.object(launcher.Gio.DesktopAppInfo, 'new', reject):
            self.failed_change('package', ValueError, 'Gio')
        self.call('rollback')
        self.assertEqual(self.target.read_text(), old)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)

    def reject_replace(self, path):
        replace = os.replace

        def reject(src, dst):
            if dst == path:
                raise OSError('replace failed')
            replace(src, dst)

        return patch.object(os, 'replace', reject)

    def test_injected_replace_failure(self):
        self.legacy()
        with self.reject_replace(self.target):
            self.failed_change('activate', OSError, 'replace failed')

    def test_injected_record_failure(self):
        self.call('activate')
        with patch.object(launcher, 'effective') as accepted, self.reject_replace(self.backup):
            self.failed_change('package', OSError, 'replace failed')
        accepted.assert_called_once()

    def legacy(self):
        old_root = self.home / 'Stage 4'
        shutil.copytree(self.project, old_root)
        old = self.template.read_text().replace('Exec=propan-track',
            f'Exec="{old_root}/scripts/run.sh"').replace('Icon='+APP_ID,
            f'Icon={old_root}/data/'+APP_ID+'.svg')
        self.target.write_text(old)
        self.target.chmod(0o640)
        return old

    def test_historical_desktop_bytes(self):
        # Independent reference digests of supported desktop templates.
        for revision, template, digest in (
            ("previous", launcher.PREVIOUS,
             "1b0f8246be1bf0dcbe1397b9d369f196c8907b7bf8034824c6d317eb69bfe8c3"),
            ("release-1", launcher.RELEASE_1,
             "c9711c3f70118a3d0c061500fb6625a068aed6e0b8ab15609d564290bf8bf6a6"),
            ("release-2", launcher.RELEASE_2,
             "0439c6e1be48d07fd26031b6630f57ca7525f6e32a345dc4fe5197de2722566f"),
        ):
            with self.subTest(revision=revision):
                self.assertEqual(sha256(template.encode()).hexdigest(), digest)

    def test_release_override_and_package_rollback(self):
        system = self.home/'system/applications'/NAME
        for template in launcher.TEMPLATES:
            with self.subTest(comment=template.splitlines()[4]):
                system.write_text(template)
                old = launcher.entry(self.project, template=template)
                self.target.write_text(old)
                self.target.chmod(0o640)
                self.assertIn('source', self.call('status'))
                self.assertIn('package', self.call('package'))
                self.assertIn('source', self.call('rollback'))
                self.assertEqual(self.target.read_bytes(), old.encode())
                self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)
                self.target.write_text(old + '# custom\n')
                before = self.files()
                self.call('package', False)
                self.assertEqual(self.files(), before)

    def test_previous_localized_entry(self):
        self.call('activate')
        previous = launcher.entry(self.project, template=launcher.PREVIOUS)
        self.assertNotEqual(previous, self.target.read_text())
        self.target.write_text(previous)
        self.call('activate')
        self.call('rollback')
        self.assertEqual(self.target.read_text(), previous)
        self.target.write_text(previous.replace('StartupNotify=true', 'StartupNotify=false'))
        self.call('activate', False)

    def test_migration(self):
        old = self.legacy()
        self.call('package', False)
        self.call('activate')
        self.call('activate')
        self.call('rollback')
        self.assertEqual(self.target.read_text(), old)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)

    def test_validator_failure_and_unknown(self):
        old = self.legacy()
        self.stub('desktop-file-validate')
        self.call('activate', False)
        self.assertEqual(self.target.read_text(), old)
        self.env['PATH'] = str(self.home/'missing')
        self.call('activate', False)
        self.assertEqual(self.target.read_text(), old)
        self.env['PATH'] = '/usr/bin'
        self.target.write_text('unrelated')
        self.call('activate', False)
        self.assertEqual(self.target.read_text(), 'unrelated')
        self.target.unlink()
        self.template.write_text(self.template.read_text() + 'InvalidKey=true\n')
        self.call('activate', False)
        self.assertFalse(self.target.exists())

    def test_missing_files(self):
        old = self.legacy()
        run = self.project/'scripts/run.sh'
        run.chmod(0o644)
        self.call('activate', False)
        run.chmod(0o755)
        self.template.with_suffix('.svg').unlink()
        self.call('activate', False)
        self.assertEqual(self.target.read_text(), old)
