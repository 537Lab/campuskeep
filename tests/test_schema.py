"""Synthetic database-version guard: an older program never rewrites a newer DB."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sync import Store


class SchemaTests(unittest.TestCase):
    def test_new_database_gets_explicit_schema_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = Store(root)
            self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], 1)
            store.db.close()

    def test_newer_database_is_left_untouched(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with sqlite3.connect(root / "history.sqlite3") as connection:
                connection.execute("PRAGMA user_version=2")
                connection.execute("CREATE TABLE marker(value TEXT)")
                connection.execute("INSERT INTO marker VALUES ('keep')")
            with self.assertRaisesRegex(RuntimeError, "history_database_created_by_newer_version"):
                Store(root)
            with sqlite3.connect(root / "history.sqlite3") as connection:
                self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 2)
                self.assertEqual(connection.execute("SELECT value FROM marker").fetchone()[0], "keep")


if __name__ == "__main__":
    unittest.main()
