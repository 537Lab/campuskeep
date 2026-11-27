"""Synthetic backup smoke test: no Canvas account or real data required."""
from contextlib import closing
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import backup


class BackupTests(unittest.TestCase):
    def test_database_and_raw_file_restore_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "data"
            root.mkdir()
            recordings = base / "recordings"
            recordings.mkdir()
            (recordings / "sample.m4a").write_bytes(b"synthetic recording")
            config = base / "config.json"
            config.write_text(json.dumps({"canvas_url": "https://canvas.example.edu", "data_root": str(root),
                                          "recordings_root": str(recordings)}), encoding="utf-8")
            with closing(sqlite3.connect(root / "history.sqlite3")) as connection:
                connection.execute("CREATE TABLE sample(value TEXT)")
                connection.execute("INSERT INTO sample VALUES ('synthetic DEMO1001')")
                connection.commit()
            (root / "raw" / "course_1").mkdir(parents=True)
            (root / "raw" / "course_1" / "sample.json").write_text('{"sample":true}', encoding="utf-8")
            (root / "assistant_shared").mkdir()
            (root / "assistant_shared" / "classroom_packet.txt").write_text("synthetic note", encoding="utf-8")
            with patch.dict(os.environ, {"CANVAS_STUDY_CONFIG": str(config)}):
                snapshot = backup.create(base / "external", include_files=True, include_recordings=True)
            self.assertEqual(backup.database_check(snapshot / "history.sqlite3"), "ok")
            with closing(sqlite3.connect(snapshot / "history.sqlite3")) as connection:
                self.assertEqual(connection.execute("SELECT value FROM sample").fetchone()[0], "synthetic DEMO1001")
            self.assertEqual((snapshot / "raw" / "course_1" / "sample.json").read_text(encoding="utf-8"), '{"sample":true}')
            self.assertEqual((snapshot / "assistant_shared" / "classroom_packet.txt").read_text(encoding="utf-8"), "synthetic note")
            self.assertEqual((snapshot / "recordings" / "sample.m4a").read_bytes(), b"synthetic recording")
            self.assertTrue((snapshot / "MANIFEST.json").is_file())
            self.assertTrue((root / "history.sqlite3").is_file())


if __name__ == "__main__":
    unittest.main()
