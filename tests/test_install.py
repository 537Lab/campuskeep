"""Source-install safety tests against disposable directories only."""
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install


class InstallTests(unittest.TestCase):
    def test_canvas_url_must_be_an_https_origin(self):
        self.assertTrue(install.valid_canvas_origin("https://canvas.example.edu"))
        for url in (
            "http://canvas.example.edu",
            "https://canvas.example.edu/api/v1",
            "https://user:pass@canvas.example.edu",
            "https://canvas.example.edu?token=secret",
            "https://canvas.example.edu:bad",
        ):
            self.assertFalse(install.valid_canvas_origin(url), url)

    def test_new_local_install_keeps_data_separate(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary) / "new-install"
            result = install.install(base, "https://canvas.example.edu", register_jobs=False)
            self.assertTrue((base / "app" / "sync.py").is_file())
            cli = base / "app" / "bin" / "campuskeep"
            self.assertTrue(cli.is_file())
            self.assertTrue(os.access(cli, os.X_OK))
            help_result = subprocess.run(
                [str(cli), "--help"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(help_result.returncode, 0, help_result.stderr)
            self.assertIn("CampusKeep", help_result.stdout)
            self.assertTrue((base / "data").is_dir())
            self.assertTrue((base / "translation_config.json").is_file())
            self.assertEqual(json.loads((base / "config.json").read_text())["data_root"], str((base / "data").resolve()))
            self.assertEqual(result["launchd"], [])

    def test_new_launchd_jobs_use_frozen_prefix_and_config_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home"
            home.mkdir()
            base = home / "Library" / "Application Support" / "CampusKeep"
            with patch.object(install.sys, "platform", "darwin"), \
                    patch.object(install, "user_home", return_value=home), \
                    patch.object(install.subprocess, "run", return_value=SimpleNamespace(returncode=0)):
                result = install.install(base, "https://canvas.example.edu", register_jobs=True)
            expected = [
                "io.github.537lab.campuskeep.sync",
                "io.github.537lab.campuskeep.web",
            ]
            self.assertEqual(result["launchd"], expected)
            agents = home / "Library" / "LaunchAgents"
            for label in expected:
                payload = plistlib.loads((agents / (label + ".plist")).read_bytes())
                self.assertEqual(payload["Label"], label)
                self.assertEqual(
                    payload["EnvironmentVariables"]["CAMPUSKEEP_CONFIG"],
                    str(base.resolve() / "config.json"),
                )
                self.assertNotIn("CANVAS_STUDY_CONFIG", payload["EnvironmentVariables"])

    def test_legacy_writer_plists_block_scheduled_install_before_writes(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home"
            agents = home / "Library" / "LaunchAgents"
            agents.mkdir(parents=True)
            for label in install.LEGACY_WRITER_LABELS:
                (agents / (label + ".plist")).write_bytes(b"synthetic plist")
            base = home / "Library" / "Application Support" / "CampusKeep"
            with patch.object(install.sys, "platform", "darwin"), \
                    patch.object(install, "user_home", return_value=home), \
                    patch.object(install.subprocess, "run") as launchctl:
                with self.assertRaisesRegex(RuntimeError, "hk.cityu.study-sync") as caught:
                    install.install(base, "https://canvas.example.edu", register_jobs=True)
            self.assertFalse(base.exists())
            launchctl.assert_not_called()
            for label in install.LEGACY_WRITER_LABELS:
                self.assertIn(label, str(caught.exception))

    def test_no_launchd_copy_remains_available_with_legacy_writer_plist(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home"
            agents = home / "Library" / "LaunchAgents"
            agents.mkdir(parents=True)
            (agents / "org.canvas-study-library.web.plist").write_bytes(b"synthetic plist")
            base = Path(temporary) / "isolated-copy"
            with patch.object(install, "user_home", return_value=home):
                result = install.install(base, "https://canvas.example.edu", register_jobs=False)
            self.assertEqual(result["launchd"], [])
            self.assertTrue((base / "app" / "sync.py").is_file())

    def test_optional_mail_job_uses_the_new_semantic_suffix(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home"
            home.mkdir()
            base = home / "Library" / "Application Support" / "CampusKeep"
            base.mkdir(parents=True)
            (base / "config.json").write_text(json.dumps({
                "canvas_url": "https://canvas.example.edu",
                "data_root": str(base / "data"),
                "mail": {"enabled": True},
            }))
            with patch.object(install.sys, "platform", "darwin"), \
                    patch.object(install, "user_home", return_value=home), \
                    patch.object(install.subprocess, "run", return_value=SimpleNamespace(returncode=0)):
                result = install.install(base, None, register_jobs=True)
            expected = [
                "io.github.537lab.campuskeep.sync",
                "io.github.537lab.campuskeep.web",
                "io.github.537lab.campuskeep.mail",
            ]
            self.assertEqual(result["launchd"], expected)

    def test_failed_application_swap_restores_previous_program(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary) / "existing-install"
            (base / "app").mkdir(parents=True)
            (base / "app" / "marker.txt").write_text("previous program")
            (base / "data").mkdir()
            (base / "data" / "user-note.txt").write_text("keep this")
            (base / "config.json").write_text(json.dumps({"canvas_url": "https://canvas.example.edu"}))
            original_rename = Path.rename

            def fail_staged_swap(path, target):
                if path.name == "app" and path.parent.name.startswith("campuskeep-install-"):
                    raise OSError("simulated application swap failure")
                return original_rename(path, target)

            with patch.object(Path, "rename", fail_staged_swap):
                with self.assertRaisesRegex(OSError, "simulated application swap failure"):
                    install.install(base, None, register_jobs=False)
            self.assertEqual((base / "app" / "marker.txt").read_text(), "previous program")
            self.assertEqual((base / "data" / "user-note.txt").read_text(), "keep this")


if __name__ == "__main__":
    unittest.main()
