"""CLI tests use only temporary config and synthetic sync records."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import campuskeep_cli


class CampusKeepCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config_path = self.root / "config.json"
        self.data_root = self.root / "data"
        self.config_path.write_text(
            json.dumps({
                "canvas_url": "https://canvas.example.edu",
                "data_root": str(self.data_root),
                "recordings_root": str(self.root / "recordings"),
            }),
            encoding="utf-8",
        )
        self.environment = patch.dict(
            os.environ, {"CANVAS_STUDY_CONFIG": str(self.config_path)}
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_sync_modes_forwarded_and_exclusive(self):
        for flag in ('--profile-only', '--account-discovery', '--metadata-only'):
            with patch.object(campuskeep_cli, '_run_script', return_value=0) as run:
                self.assertEqual(campuskeep_cli.main(['sync', flag]), 0)
                self.assertEqual(run.call_args.args[1:], ('sync.py', flag))
        with contextlib.redirect_stderr(io.StringIO()):
            for first, second in [('--profile-only','--account-discovery'),
                                  ('--profile-only','--metadata-only'),
                                  ('--account-discovery','--metadata-only')]:
                with self.assertRaises(SystemExit) as error:
                    campuskeep_cli.main(['sync', first, second])
                self.assertEqual(error.exception.code, 2)
        self.assertFalse(self.data_root.exists())

    def test_doctor_is_local_metadata_only_and_reports_missing_config(self):
        import keychain_setup
        with patch.object(keychain_setup,'inspect_credential',return_value={'status':'present'}), patch.object(campuskeep_cli,'_run_script',side_effect=AssertionError('external command')):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(campuskeep_cli.main(['doctor']),0)
            result=json.loads(output.getvalue())
            self.assertFalse(result['canvas_contacted'])
            self.assertFalse(result['secret_read'])
            self.assertEqual(result['config'],'ready')
            self.config_path.unlink()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(campuskeep_cli.main(['doctor']),1)
        self.assertFalse(self.data_root.exists())

    def test_sync_help_is_bilingual(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            campuskeep_cli.main(['sync', '--help'])
        for value in ('--profile-only','--account-discovery','--metadata-only','隔离','Isolated'):
            self.assertIn(value, output.getvalue())

    def test_status_reads_saved_state_and_labels_it_as_not_live(self):
        self.data_root.mkdir()
        result_path = self.data_root / "RUN_RESULT.json"
        result_path.write_text(
            json.dumps({
                "status": "partial_failure",
                "at": "2035-05-17T09:00:00+00:00",
                "source_generation_id": "synthetic-generation",
                "errors": [["course-1", "files", "HTTP_403"]],
            }),
            encoding="utf-8",
        )
        before = result_path.stat().st_mtime_ns
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = campuskeep_cli.main(["status"])
        self.assertEqual(code, 0)
        self.assertIn("not a live Canvas check", output.getvalue())
        self.assertIn("partial_failure", output.getvalue())
        self.assertIn("synthetic-generation", output.getvalue())
        self.assertEqual(result_path.stat().st_mtime_ns, before)

    def test_status_without_a_record_does_not_create_data(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = campuskeep_cli.main(["status"])
        self.assertEqual(code, 0)
        self.assertIn("did not contact Canvas", output.getvalue())
        self.assertFalse(self.data_root.exists())

    def assert_status_record_rejected_without_writes(self):
        paths = [self.config_path, *self.data_root.iterdir()]
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), \
                patch.object(campuskeep_cli, '_run_script', side_effect=AssertionError('external command')):
            self.assertEqual(campuskeep_cli.main(['status']), 1)
        self.assertEqual(output.getvalue(), '')
        self.assertEqual(errors.getvalue(), 'The saved sync result could not be read.\n')
        self.assertEqual(set(self.data_root.iterdir()), set(paths) - {self.config_path})
        self.assertEqual(before, {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths})

    def test_status_rejects_non_object_latest_records(self):
        self.data_root.mkdir()
        for value in ([], None, True, 42, 'synthetic-private-value'):
            with self.subTest(value=value):
                (self.data_root / 'RUN_RESULT.json').write_text(json.dumps(value), encoding='utf-8')
                self.assert_status_record_rejected_without_writes()

    def test_status_rejects_non_object_fallback_records(self):
        self.data_root.mkdir()
        for value in ([], None, False, 3.5, 'synthetic-private-value'):
            with self.subTest(value=value):
                (self.data_root / 'LAST_COMPLETED_RUN.json').write_text(json.dumps(value), encoding='utf-8')
                self.assert_status_record_rejected_without_writes()

    def test_status_rejects_invalid_json_and_encoding(self):
        self.data_root.mkdir()
        for payload in (b'{"status":', b'\xff'):
            with self.subTest(payload=payload):
                (self.data_root / 'RUN_RESULT.json').write_bytes(payload)
                self.assert_status_record_rejected_without_writes()

    def test_status_does_not_mask_invalid_latest_with_old_success(self):
        self.data_root.mkdir()
        (self.data_root / 'LAST_COMPLETED_RUN.json').write_text('{"status":"success"}', encoding='utf-8')
        for payload in ('null', '{"status":'):
            with self.subTest(payload=payload):
                (self.data_root / 'RUN_RESULT.json').write_text(payload, encoding='utf-8')
                self.assert_status_record_rejected_without_writes()

    def test_status_still_uses_completed_record_when_latest_is_absent(self):
        self.data_root.mkdir()
        record = self.data_root / 'LAST_COMPLETED_RUN.json'
        record.write_text('{"status":"success","at":"2035-05-17T09:00:00Z"}', encoding='utf-8')
        before = (record.read_bytes(), record.stat().st_mtime_ns)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), \
                patch.object(campuskeep_cli, '_run_script', side_effect=AssertionError('external command')):
            self.assertEqual(campuskeep_cli.main(['status']), 0)
        self.assertIn('not a live Canvas check', output.getvalue())
        self.assertIn('status: success', output.getvalue())
        self.assertEqual(before, (record.read_bytes(), record.stat().st_mtime_ns))
        self.assertFalse((self.data_root / 'RUN_RESULT.json').exists())

    def test_status_handles_record_read_failure(self):
        self.data_root.mkdir()
        record = self.data_root / 'RUN_RESULT.json'
        record.write_text('{"status":"success"}', encoding='utf-8')
        original = Path.read_text
        def read_text(path, *args, **kwargs):
            if path == record:
                raise PermissionError('synthetic permission failure')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'read_text', read_text):
            self.assert_status_record_rejected_without_writes()

    def test_sync_dispatches_to_the_existing_script_and_returns_its_code(self):
        completed = SimpleNamespace(returncode=17)
        with patch.object(campuskeep_cli.subprocess, "run", return_value=completed) as run:
            code = campuskeep_cli.main(["sync"])
        self.assertEqual(code, 17)
        command = run.call_args.args[0]
        self.assertEqual(command[0], sys.executable)
        self.assertEqual(Path(command[1]).name, "sync.py")

    def test_bare_entry_point_only_displays_help(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = campuskeep_cli.main([])
        self.assertEqual(code, 0)
        self.assertIn("usage: campuskeep", output.getvalue())
        self.assertFalse(self.data_root.exists())


if __name__ == "__main__":
    unittest.main()
