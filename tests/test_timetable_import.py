"""ICS import contract tests."""

import copy
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import timetable


class MemoryStore:
    def __init__(self, rows, lock):
        self.rows = copy.deepcopy(rows)
        self.writes = []
        self.lock = lock

    def setting(self, key, default):
        assert key == timetable.TIMETABLE_KEY
        assert self.lock.locked(), "Store access must hold the workbook lock"
        return self.rows

    def set_setting(self, key, rows):
        assert key == timetable.TIMETABLE_KEY
        assert self.lock.locked(), "Store access must hold the workbook lock"
        self.writes.append(copy.deepcopy(rows))
        self.rows = copy.deepcopy(rows)


def workbook(rows=()):
    lock = threading.Lock()
    return SimpleNamespace(lock=lock, store=MemoryStore(list(rows), lock))


def entry(index, source="manual"):
    return {
        "id": f"saved-{index:04d}",
        "title": f"Course {index:04d}",
        "course_scope": "",
        "weekday": 1,
        "start_time": "09:00",
        "end_time": "09:50",
        "location": "Room A",
        "teacher": "",
        "note": "",
        "source": source,
    }


def calendar(indices):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0"]
    for index in indices:
        lines.extend([
            "BEGIN:VEVENT",
            f"SUMMARY:Course {index:04d}",
            "DTSTART:20261214T090000",
            "DTEND:20261214T095000",
            "RRULE:FREQ=WEEKLY;BYDAY=MO",
            "LOCATION:Room A",
            "END:VEVENT",
        ])
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)


class TimetableImportTests(unittest.TestCase):
    def assert_counts(self, result, imported, parsed, total):
        self.assertEqual(
            {key: result[key] for key in ("imported", "parsed", "total")},
            {"imported": imported, "parsed": parsed, "total": total},
        )

    def assert_unchanged(self, wb, before):
        self.assertEqual(wb.store.rows, before)
        self.assertEqual(wb.store.writes, [])
        self.assertFalse(wb.lock.locked())

    def assert_rejected(self, wb, indices, error, replace_ics=False):
        before = copy.deepcopy(wb.store.rows)
        # Run the atomicity checks even if the expected exception is missing.
        try:
            with self.assertRaisesRegex(ValueError, f"^{error}$"):
                timetable.import_ics(wb, calendar(indices), replace_ics=replace_ics)
        finally:
            self.assert_unchanged(wb, before)

    def test_imports_all_121_and_150_entries(self):
        for count in (121, 150):
            with self.subTest(count=count):
                wb = workbook()
                result = timetable.import_ics(wb, calendar(range(count)))
                self.assert_counts(result, count, count, count)
                self.assertEqual(len(wb.store.rows), count)
                self.assertEqual(
                    {row["title"] for row in wb.store.rows},
                    {entry(i)["title"] for i in range(count)},
                )
                self.assertTrue(all(row["source"] == "ics" for row in wb.store.rows))
                self.assertEqual(len(wb.store.writes), 1)

    def test_input_duplicates_do_not_consume_capacity(self):
        wb = workbook()
        result = timetable.import_ics(wb, calendar(list(range(150)) * 2))
        self.assert_counts(result, 150, 150, 150)
        self.assertEqual(len(wb.store.rows), 150)
        self.assertEqual(len({row["title"] for row in wb.store.rows}), 150)
        self.assertEqual(len(wb.store.writes), 1)

    def test_151_unique_inputs_are_rejected_without_writing(self):
        for copies in (1, 2):
            for replace in (False, True):
                with self.subTest(copies=copies, replace=replace):
                    wb = workbook([entry(900), entry(901, "ics")])
                    self.assert_rejected(
                        wb, list(range(151)) * copies,
                        "timetable_limit_reached", replace_ics=replace,
                    )

    def test_merge_above_150_is_rejected_without_partial_write(self):
        wb = workbook([entry(i) for i in range(149)])
        # One existing duplicate plus two new entries would total 151.
        self.assert_rejected(wb, [0, 149, 150], "timetable_limit_reached")

    def test_merge_exactly_150_counts_only_new_entries(self):
        existing = [entry(i) for i in range(149)]
        wb = workbook(existing)
        result = timetable.import_ics(wb, calendar([0, 149, 149]))
        self.assert_counts(result, 1, 2, 150)
        self.assertEqual(wb.store.rows[:149], existing)
        self.assertEqual(wb.store.rows[-1]["title"], entry(149)["title"])
        self.assertEqual(wb.store.rows[-1]["source"], "ics")
        self.assertEqual(len(wb.store.writes), 1)

    def test_replace_all_manual_collisions_preserves_old_ics_on_error(self):
        wb = workbook([entry(0), entry(1), entry(900, "ics")])
        self.assert_rejected(
            wb, [0, 1, 0], "timetable_replace_empty", replace_ics=True,
        )

    def test_replace_keeps_manual_and_removes_old_imports(self):
        manual = entry(0)
        wb = workbook([manual, entry(900, "ics"), entry(901, "ics")])
        result = timetable.import_ics(
            wb, calendar([0, 1, 2, 1]), replace_ics=True,
        )
        self.assert_counts(result, 2, 3, 3)
        self.assertEqual(wb.store.rows[0], manual)
        self.assertEqual(
            [(row["title"], row["source"]) for row in wb.store.rows],
            [(entry(0)["title"], "manual"),
             (entry(1)["title"], "ics"),
             (entry(2)["title"], "ics")],
        )
        self.assertEqual(len(wb.store.writes), 1)

    def test_replace_capacity_uses_retained_manual_rows(self):
        for new_count in (2, 3):
            with self.subTest(new_count=new_count):
                manual = [entry(i) for i in range(148)]
                wb = workbook(manual + [entry(900, "ics"), entry(901, "ics")])
                indices = list(range(148, 148 + new_count))
                if new_count == 3:
                    self.assert_rejected(
                        wb, indices, "timetable_limit_reached", replace_ics=True,
                    )
                else:
                    result = timetable.import_ics(wb, calendar(indices), replace_ics=True)
                    self.assert_counts(result, 2, 2, 150)
                    self.assertEqual(wb.store.rows[:148], manual)
                    self.assertEqual(
                        {row["title"] for row in wb.store.rows[148:]},
                        {entry(i)["title"] for i in indices},
                    )
                    self.assertEqual(len(wb.store.writes), 1)

    def test_ordinary_duplicates_do_not_write(self):
        for source in ("manual", "ics"):
            with self.subTest(source=source):
                # A full store must still accept an import containing only duplicates.
                wb = workbook([entry(i, source) for i in range(150)])
                before = copy.deepcopy(wb.store.rows)
                result = timetable.import_ics(wb, calendar([0, 1, 0]))
                self.assert_counts(result, 0, 2, 150)
                self.assert_unchanged(wb, before)

    def test_replace_manual_duplicates_without_old_ics_is_noop(self):
        wb = workbook([entry(0), entry(1)])
        before = copy.deepcopy(wb.store.rows)
        result = timetable.import_ics(wb, calendar([0, 1, 0]), replace_ics=True)
        self.assert_counts(result, 0, 2, 2)
        self.assert_unchanged(wb, before)


if __name__ == "__main__":
    unittest.main()
