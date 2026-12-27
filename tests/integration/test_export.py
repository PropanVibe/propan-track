"""Synchronous submission, async filesystem errors and cancellation in Gio."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from gi.repository import Gio, GLib

from propan_track.rules.export import PreparedExport, ExportState
from propan_track.services.export import GioFileWriter
from tests.native import until


class TestFileWriter(unittest.TestCase):
    def test_rejected_submission_and_real_failure_then_retry(self):
        data = GLib.Bytes.new(b"prepared")
        op = PreparedExport(data, "test.png")
        writer = GioFileWriter(Gio.Cancellable())
        rejected = Mock()
        rejected.replace_contents_bytes_async.side_effect = GLib.Error.new_literal(
            Gio.io_error_quark(), "permission denied", Gio.IOErrorEnum.PERMISSION_DENIED)
        finished = Mock()
        op.select(rejected, "test.png")
        op.write(writer, finished)
        finished.assert_called_once_with(False, rejected)
        self.assertEqual(op.state, ExportState.RETRY)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing" / "test.png"
            target = Gio.File.new_for_path(str(path))
            for ok in (False, True):
                if ok:
                    path.parent.mkdir()
                op.select(target, path.name)
                op.write(writer, finished)
                until(lambda: op.state != ExportState.WRITING)
                finished.assert_called_with(ok, target)
            self.assertEqual(path.read_bytes(), data.get_data())

    def test_cancelled_native_write_has_no_consumer(self):
        with tempfile.TemporaryDirectory() as tmp:
            cancel = Gio.Cancellable()
            cancel.cancel()
            target = Gio.File.new_for_path(str(Path(tmp) / "file.png"))
            callback = Mock()
            with patch.object(target, "replace_contents_finish", wraps=target.replace_contents_finish) as finish:
                GioFileWriter(cancel).write(target, GLib.Bytes.new(b"png"), callback)
                until(lambda: finish.called)
            callback.assert_not_called()
