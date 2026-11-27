"""Synthetic configuration and daylight-saving date checks."""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import settings


class SettingsTests(unittest.TestCase):
    def test_macos_defaults_and_tilde_paths_use_process_owner_home(self):
        identity=SimpleNamespace(pw_name='example',pw_dir='/Users/example')
        with patch.object(settings.sys,'platform','darwin'), patch.object(settings,'local_identity',return_value=identity), patch.dict(os.environ,{'HOME':'/tmp/obsolete-home'},clear=True):
            self.assertEqual(settings.base_dir(),Path('/Users/example/Library/Application Support/CampusKeep'))
            self.assertEqual(settings.expand_user_path('~/Documents'),Path('/Users/example/Documents'))
            self.assertEqual(settings.config_path(),settings.base_dir()/'config.json')

    def test_campuskeep_config_has_priority_and_legacy_alias_still_works(self):
        new_path = "/tmp/campuskeep-config.json"
        legacy_path = "/tmp/legacy-canvas-config.json"
        with patch.dict(os.environ, {
            "CAMPUSKEEP_CONFIG": new_path,
            "CANVAS_STUDY_CONFIG": legacy_path,
        }, clear=True):
            self.assertEqual(settings.config_path(), Path(new_path))
        with patch.dict(os.environ, {"CANVAS_STUDY_CONFIG": legacy_path}, clear=True):
            self.assertEqual(settings.config_path(), Path(legacy_path))

    def test_named_timezone_keeps_future_dst_rules(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "config.json"
            config.write_text(json.dumps({"canvas_url": "https://canvas.example.edu",
                                          "timezone": "America/New_York"}))
            with patch.dict(os.environ, {"CANVAS_STUDY_CONFIG": str(config)}):
                zone = settings.timezone()
            winter = dt.datetime(2026, 1, 15, tzinfo=dt.timezone.utc).astimezone(zone)
            summer = dt.datetime(2026, 7, 15, tzinfo=dt.timezone.utc).astimezone(zone)
            self.assertEqual(winter.utcoffset(), dt.timedelta(hours=-5))
            self.assertEqual(summer.utcoffset(), dt.timedelta(hours=-4))

    def test_canvas_config_rejects_path_and_query(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "config.json"
            for bad in ("https://canvas.example.edu/api/v1", "https://canvas.example.edu?key=secret", "https://canvas.example.edu:bad", "https://canvas.example.edu:0"):
                config.write_text(json.dumps({"canvas_url": bad}))
                with patch.dict(os.environ, {"CANVAS_STUDY_CONFIG": str(config)}):
                    with self.assertRaisesRegex(ValueError, "canvas_url_must_be_https_origin"):
                        settings.load_config()

    def test_malformed_configuration_fails_before_runtime_work(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'config.json'
            samples=[[],{'canvas_url':'https://canvas.example.edu','canvas_budget_seconds':0},
                     {'canvas_url':'https://canvas.example.edu','canvas_budget_seconds':'600'},
                     {'canvas_url':'https://canvas.example.edu','data_root':None},
                     {'canvas_url':'https://canvas.example.edu','cloud_adapter':[]}]
            with patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(path)}):
                for sample in samples:
                    path.write_text(json.dumps(sample))
                    with self.assertRaises(ValueError):settings.load_config()


if __name__ == "__main__":
    unittest.main()
