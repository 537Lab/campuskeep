"""Metadata status uses synthetic records; no Canvas or Keychain access."""
import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import campuskeep_cli
import metadata_status


class MetadataStatusTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "data"
        self.meta = self.root / "metadata-only"
        self.config = {"data_root": str(self.root)}
        self.now = dt.datetime(2035, 5, 17, 9, tzinfo=dt.timezone.utc)
        self.result = {
            "mode": "metadata-only", "status": "paused",
            "reason": "run_budget_exceeded", "full_sync_completed": False,
            "files_downloaded": 0, "file_transfers": "intentionally_skipped",
            "resumable": True,
        }
        self.checkpoint = {
            "schema": 1, "started_at": (self.now - dt.timedelta(hours=1)).isoformat(),
            "state": "collecting", "scopes": {"synthetic-private-scope": {}},
            "runs": ["synthetic-private-run"],
        }

    def save(self, name, value):
        self.meta.mkdir(parents=True, exist_ok=True)
        (self.meta / name).write_text(json.dumps(value), encoding="utf-8")

    def inspect(self):
        return metadata_status.inspect_metadata(self.config, self.now)

    def snapshot(self):
        if not self.root.exists():
            return {}
        return {str(path.relative_to(self.root)): (path.read_bytes(), path.stat().st_mtime_ns)
                for path in self.root.rglob("*") if path.is_file()}

    def test_absence_does_not_create_data_or_fall_back_to_canonical(self):
        summary, code = self.inspect()
        self.assertEqual(code, 0)
        self.assertEqual(summary["status"], "not_started")
        self.assertFalse(self.root.exists())
        self.root.mkdir()
        (self.root / "RUN_RESULT.json").write_text('{"status":"success"}')
        (self.root / "LAST_COMPLETED_RUN.json").write_text('{"status":"success"}')
        before = self.snapshot()
        self.assertEqual(self.inspect()[0]["status"], "not_started")
        self.assertEqual(before, self.snapshot())

    def test_orphan_checkpoint_never_suggests_resume(self):
        self.save("SYNC_CHECKPOINT.json", self.checkpoint)
        summary, code = self.inspect()
        self.assertEqual(code, 0)
        self.assertEqual(summary["status"], "not_started")
        self.assertEqual(summary["next_action"], "none")

    def test_paused_result_reports_window_without_changing_files(self):
        self.save("METADATA_RESULT.json", self.result)
        self.save("SYNC_CHECKPOINT.json", self.checkpoint)
        before = self.snapshot()
        summary, code = self.inspect()
        self.assertEqual(code, 0)
        self.assertEqual(summary["status"], "paused")
        self.assertEqual(summary["checkpoint"]["state"], "available")
        self.assertEqual(summary["checkpoint"]["remaining_seconds"], 3600)
        self.assertEqual(summary["checkpoint"]["saved_scopes"], 1)
        self.assertEqual(summary["next_action"], "review_then_rerun_metadata_sync")
        self.assertFalse(summary["full_sync_completed"])
        self.assertEqual(before, self.snapshot())
        self.assertNotIn("synthetic-private", json.dumps(summary))

    def test_exact_window_boundaries_and_future_clock(self):
        self.save("METADATA_RESULT.json", self.result)
        for age, state in ((0, "available"), (7199, "available"), (7200, "expired"),
                           (7201, "expired"), (-1, "future")):
            with self.subTest(age=age):
                self.checkpoint["started_at"] = (self.now - dt.timedelta(seconds=age)).isoformat()
                self.save("SYNC_CHECKPOINT.json", self.checkpoint)
                summary, code = self.inspect()
                self.assertEqual(code, 0)
                self.assertEqual(summary["checkpoint"]["state"], state)
                self.assertEqual(summary["next_action"] != "none", state == "available")

    def test_offset_timestamp_is_normalized_to_utc(self):
        self.checkpoint["started_at"] = "2035-05-17T16:00:00+08:00"
        self.save("SYNC_CHECKPOINT.json", self.checkpoint)
        summary, code = self.inspect()
        self.assertEqual(code, 0)
        self.assertEqual(summary["checkpoint"]["started_at"], "2035-05-17T08:00:00+00:00")

    def test_complete_checkpoint_never_suggests_reuse(self):
        self.checkpoint["state"] = "complete"
        self.save("METADATA_RESULT.json", self.result)
        self.save("SYNC_CHECKPOINT.json", self.checkpoint)
        summary, code = self.inspect()
        self.assertEqual(code, 0)
        self.assertEqual(summary["checkpoint"]["state"], "complete")
        self.assertEqual(summary["next_action"], "none")

    def test_only_stored_retry_outcomes_suggest_manual_rerun(self):
        self.save("SYNC_CHECKPOINT.json", self.checkpoint)
        for status in metadata_status.STATUSES:
            with self.subTest(status=status):
                self.result["status"] = status
                self.save("METADATA_RESULT.json", self.result)
                summary, code = self.inspect()
                self.assertEqual(code, 0)
                retry = status in ("paused", "deferred", "failed", "partial_failure")
                self.assertEqual(summary["next_action"] != "none", retry)

    def test_non_object_and_broken_json_are_diagnostic_errors(self):
        for name in ("METADATA_RESULT.json", "SYNC_CHECKPOINT.json"):
            for payload in (b"null", b"[]", b"true", b"42", b'"PRIVATE"', b"{", b"\xff"):
                with self.subTest(name=name, payload=payload):
                    self.meta.mkdir(parents=True, exist_ok=True)
                    (self.meta / name).write_bytes(payload)
                    before = self.snapshot()
                    summary, code = self.inspect()
                    self.assertEqual(code, 1)
                    self.assertTrue(summary["diagnostics"])
                    self.assertNotIn("PRIVATE", json.dumps(summary))
                    self.assertEqual(before, self.snapshot())
                    (self.meta / name).unlink()

    def test_invalid_known_result_fields_are_rejected(self):
        for key, value in (("mode", "full"), ("status", []), ("courses", True),
                           ("failed_requests", -1), ("limited_requests", "PRIVATE"),
                           ("completed_endpoints", None), ("resumable", "PRIVATE"),
                           ("full_sync_completed", True), ("files_downloaded", 1),
                           ("file_transfers", "PRIVATE"), ("reason", [])):
            with self.subTest(key=key):
                self.save("METADATA_RESULT.json", dict(self.result, **{key: value}))
                summary, code = self.inspect()
                self.assertEqual(code, 1)
                self.assertEqual(summary["status"], "unavailable")
                self.assertNotIn("PRIVATE", json.dumps(summary))

    def test_unknown_strings_and_private_fields_are_not_echoed(self):
        record = dict(self.result, status="PRIVATE\x1b[2J", reason="https://invalid/?token=PRIVATE",
                      errors=[["PRIVATE", "PRIVATE", "PRIVATE"]], profile={"name": "PRIVATE"})
        self.save("METADATA_RESULT.json", record)
        summary, code = self.inspect()
        self.assertEqual(code, 0)
        self.assertEqual(summary["status"], "unknown")
        self.assertEqual(summary["reason"], "unknown")
        self.assertNotIn("PRIVATE", json.dumps(summary))

    def test_invalid_checkpoint_shape_or_timestamp_is_rejected(self):
        self.save("METADATA_RESULT.json", self.result)
        for key, value in (("schema", True), ("schema", 2), ("state", []),
                           ("scopes", []), ("runs", [42]), ("started_at", None),
                           ("started_at", "2035-05-17T08:00:00"),
                           ("started_at", "PRIVATE"),
                           ("started_at", "9999-12-31T23:59:59+00:00")):
            with self.subTest(key=key, value=value):
                self.save("SYNC_CHECKPOINT.json", dict(self.checkpoint, **{key: value}))
                summary, code = self.inspect()
                self.assertEqual(code, 1)
                self.assertEqual(summary["checkpoint"]["state"], "invalid")
                self.assertEqual(summary["next_action"], "none")

    def test_missing_checkpoint_is_normal_even_when_saved_status_is_failed(self):
        self.result["status"] = "failed"
        self.save("METADATA_RESULT.json", self.result)
        summary, code = self.inspect()
        self.assertEqual(code, 0)
        self.assertEqual(summary["status"], "failed")
        self.assertEqual(summary["checkpoint"]["state"], "missing")

    def test_read_failure_uses_fixed_diagnostic_only(self):
        self.save("METADATA_RESULT.json", self.result)
        original = Path.read_text
        def read(path, *args, **kwargs):
            if path.name == "METADATA_RESULT.json":
                raise PermissionError("PRIVATE")
            return original(path, *args, **kwargs)
        with patch.object(Path, "read_text", read):
            summary, code = self.inspect()
        self.assertEqual(code, 1)
        self.assertEqual(summary["diagnostics"], ["metadata_result_unreadable"])
        self.assertNotIn("PRIVATE", json.dumps(summary))

    def test_result_and_checkpoint_aliases_are_rejected(self):
        self.meta.mkdir(parents=True)
        target = self.root / "PRIVATE.json"
        target.write_text(json.dumps(self.result))
        for name in ("METADATA_RESULT.json", "SYNC_CHECKPOINT.json"):
            for link in (lambda p: p.symlink_to(target), lambda p: os.link(target, p)):
                with self.subTest(name=name, link=link):
                    path = self.meta / name
                    link(path)
                    summary, code = self.inspect()
                    self.assertEqual(code, 1)
                    self.assertIn("unsafe_alias", " ".join(summary["diagnostics"]))
                    path.unlink()

    def test_non_regular_records_are_rejected_without_opening(self):
        self.meta.mkdir(parents=True)
        for name in ("METADATA_RESULT.json", "SYNC_CHECKPOINT.json"):
            for kind in ("fifo", "directory"):
                with self.subTest(name=name, kind=kind):
                    path = self.meta / name
                    if kind == "fifo":
                        os.mkfifo(path)
                    else:
                        path.mkdir()
                    with patch.object(Path, "read_text", side_effect=AssertionError("non-regular file opened")):
                        summary, code = self.inspect()
                    self.assertEqual(code, 1)
                    self.assertIn("invalid", " ".join(summary["diagnostics"]))
                    if kind == "fifo":
                        path.unlink()
                    else:
                        path.rmdir()

    def test_metadata_directory_alias_is_rejected(self):
        self.root.mkdir()
        self.meta.symlink_to(self.root, target_is_directory=True)
        summary, code = self.inspect()
        self.assertEqual(code, 1)
        self.assertEqual(summary["diagnostics"], ["metadata_storage_unsafe_alias"])

    def test_metadata_root_lookup_failure_does_not_escape(self):
        original = Path.is_symlink
        def is_symlink(path):
            if path == self.meta:
                raise PermissionError("PRIVATE")
            return original(path)
        with patch.object(Path, "is_symlink", is_symlink):
            summary, code = self.inspect()
        self.assertEqual(code, 1)
        self.assertEqual(summary["diagnostics"], ["metadata_storage_unreadable"])
        self.assertNotIn("PRIVATE", json.dumps(summary))

    def test_cli_json_and_text_do_not_dispatch_work(self):
        self.save("METADATA_RESULT.json", self.result)
        with patch.object(campuskeep_cli, "load_config", return_value=self.config), \
                patch.object(campuskeep_cli, "_run_script", side_effect=AssertionError("work dispatched")), \
                patch.dict(sys.modules, {"keychain_setup": None, "sync_checkpoint": None}):
            for arguments in (["status", "--metadata-only", "--json"], ["status", "--metadata-only"]):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(campuskeep_cli.main(arguments), 0)
                if "--json" in arguments:
                    self.assertEqual(json.loads(output.getvalue())["status"], "paused")
                else:
                    self.assertIn("not a live Canvas check", output.getvalue())
                    self.assertIn("不代表完整文件备份", output.getvalue())

    def test_json_requires_metadata_mode_and_help_is_bilingual(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            campuskeep_cli.main(["status", "--json"])
        self.assertEqual(error.exception.code, 2)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            campuskeep_cli.main(["status", "--help"])
        for text in ("--metadata-only", "--json", "读取", "Read isolated"):
            self.assertIn(text, output.getvalue())

    def test_reader_accepts_actual_synthetic_writer_pause_and_completion(self):
        import sync
        from test_sync import ModeAPI
        class PausingAPI(ModeAPI):
            stop = True
            def get(self, path, params=None):
                if path == "users/self/groups" and self.stop:
                    raise sync.Failure("run_budget_exceeded_retry_scheduled")
                return super().get(path, params)
        api = PausingAPI()
        with patch.object(sync, "ensure_awake", return_value=None):
            paused = sync.run_metadata_only(self.config, api)
            self.assertEqual(paused["status"], "paused")
            before = self.snapshot()
            summary, code = metadata_status.inspect_metadata(self.config)
            self.assertEqual(code, 0)
            self.assertEqual(summary["next_action"], "review_then_rerun_metadata_sync")
            self.assertEqual(before, self.snapshot())
            api.stop = False
            completed = sync.run_metadata_only(self.config, api)
        self.assertEqual(completed["status"], "success")
        summary, code = metadata_status.inspect_metadata(self.config)
        self.assertEqual(code, 0)
        self.assertEqual(summary["status"], "success")
        self.assertEqual(summary["checkpoint"]["state"], "complete")
        self.assertEqual(summary["resumed_scopes"], 1)
        self.assertFalse((self.root / "RUN_RESULT.json").exists())


if __name__ == "__main__":
    unittest.main()
