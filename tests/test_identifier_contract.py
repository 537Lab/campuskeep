"""Synthetic checks for the public install's frozen identifiers."""
import sys
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
import build_native
import install
import native_reminders
import settings
import workbench_server


class IdentifierContractTests(unittest.TestCase):
    def test_bundle_url_keychain_mirror_and_application_names(self):
        self.assertEqual(settings.IDENTIFIER_PREFIX, "io.github.537lab.campuskeep")
        self.assertEqual(settings.BUNDLE_IDENTIFIER, "io.github.537lab.campuskeep.app")
        self.assertEqual(settings.APP_BUNDLE_NAME, "CampusKeep.app")
        self.assertEqual(settings.APP_EXECUTABLE_NAME, "CampusKeep")
        self.assertEqual(settings.MIRROR_NAME, "CampusKeep")
        self.assertEqual(settings.URL_SCHEME, "campuskeep")
        self.assertEqual(settings.REMINDER_KEY_PREFIX, "CampusKeepKey:")
        self.assertEqual(settings.KEYCHAIN_PREFIX, "io.github.537lab.campuskeep.")
        self.assertEqual(settings.TOKEN_SERVICE, settings.KEYCHAIN_PREFIX + "canvas-token")
        self.assertEqual(settings.GMAIL_CLIENT_SERVICE, settings.KEYCHAIN_PREFIX + "gmail-client")
        self.assertEqual(settings.GMAIL_TOKEN_SERVICE, settings.KEYCHAIN_PREFIX + "gmail-readonly")
        self.assertEqual(settings.RCLONE_CONFIG_SERVICE, settings.KEYCHAIN_PREFIX + "rclone-config")

    def test_native_bundle_uses_the_frozen_bundle_and_scheme(self):
        metadata = build_native.plist()
        self.assertEqual(metadata["CFBundleIdentifier"], "io.github.537lab.campuskeep.app")
        self.assertEqual(metadata["CFBundleDisplayName"], "CampusKeep")
        self.assertEqual(metadata["CFBundleExecutable"], settings.APP_EXECUTABLE_NAME)
        self.assertEqual(metadata["CFBundleURLTypes"][0]["CFBundleURLSchemes"], ["campuskeep"])
        self.assertEqual(build_native.APP_BUNDLE_NAME, "CampusKeep.app")

    def test_new_reminder_list_uses_the_campuskeep_title(self):
        swift = (ROOT / "macos" / "main.swift").read_text(encoding="utf-8")
        self.assertIn('let listTitle = "CampusKeep 学习事项"', swift)

    def test_reminder_writer_uses_the_new_deep_link_without_touching_reminders(self):
        self.assertEqual(native_reminders.local_detail_url("synthetic-key"),
                         "campuskeep://tasks?key=synthetic-key")
        swift = (ROOT / "macos" / "main.swift").read_text(encoding="utf-8")
        host = (ROOT / "macos" / "DesktopHost.swift").read_text(encoding="utf-8")
        self.assertIn('note.hasPrefix("CampusKeepKey:")', swift)
        self.assertIn('reminder.notes = "CampusKeepKey:"', swift)
        self.assertIn('u.scheme=="campuskeep"', host)

    def test_new_launchd_prefix_is_shared_with_bundle_identifier(self):
        self.assertEqual(install.LAUNCHD_PREFIX, "io.github.537lab.campuskeep")
        self.assertTrue(settings.BUNDLE_IDENTIFIER.startswith(install.LAUNCHD_PREFIX + "."))

    def test_native_activation_updates_only_the_new_web_job(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home"
            agents = home / "Library" / "LaunchAgents"
            agents.mkdir(parents=True)
            base = home / "Library" / "Application Support" / "CampusKeep"
            app = base / "app"
            app.mkdir(parents=True)
            (app / "workbench_server.py").write_text("# synthetic runtime\n")
            label = "io.github.537lab.campuskeep.web"
            plist_path = agents / (label + ".plist")
            plist_path.write_bytes(plistlib.dumps({
                "Label": label,
                "ProgramArguments": ["python3", "workbench_server.py"],
                "EnvironmentVariables": {},
            }))
            bundle = home / "Applications" / "CampusKeep.app"
            with patch.object(build_native, "user_home", return_value=home), \
                    patch.object(build_native.subprocess, "run", return_value=type("Result", (), {"returncode": 0})()):
                build_native.activate_service(bundle, base)
            payload = plistlib.loads(plist_path.read_bytes())
            self.assertEqual(payload["Label"], label)
            self.assertEqual(payload["ProgramArguments"][0],
                             str(bundle / "Contents" / "MacOS" / "CampusKeep"))
            self.assertEqual(payload["EnvironmentVariables"]["CAMPUSKEEP_CONFIG"],
                             str(base.resolve() / "config.json"))
            self.assertEqual(payload["EnvironmentVariables"]["CAMPUSKEEP_PYTHON"], sys.executable)

    def test_workbench_default_binary_uses_the_new_app_path(self):
        with patch.object(workbench_server, "user_home", return_value=Path("/Users/example")):
            self.assertEqual(
                workbench_server.default_native_binary(),
                Path("/Users/example/Applications/CampusKeep.app/Contents/MacOS/CampusKeep"),
            )


if __name__ == "__main__":
    unittest.main()
