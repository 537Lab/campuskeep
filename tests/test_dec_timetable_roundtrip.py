"""Offline timetable import, edit and export round trips."""
import unittest

import timetable
from calendar_export import export_ics_bytes
from test_dec_ics import event, local_timezone, slots
from test_timetable_import import entry, workbook


class TimetableRoundtripTests(unittest.TestCase):
    def test_folded_export_has_one_date_and_preserves_escapes(self):
        title = "图形学" * 8 + r" C:\notes\New, A;B"
        task = dict(kind="manual", key="demo", title=title, course="CS1234",
                    due_epoch=1796119200, note="第一行\n" + r"\newcommand")
        with local_timezone("UTC"):
            row, = timetable.parse_ics_timetable(export_ics_bytes({"tasks": [task]}).decode())
        self.assertEqual(row["title"], "[个人计划] CS1234 · " + title)
        self.assertTrue(row["note"].endswith(r"第一行 \newcommand"))
        self.assertEqual(row["start_date"], row["end_date"])

    def test_invalid_replace_never_erases_existing_lessons(self):
        wb = workbook([entry(1, "ics")])
        for text in (event().split("END:VCALENDAR")[0], event() + "\n" + event(start="DTSTART:broken"),
                     event(extra="STATUS:cancelled"), event() + "\n" + event(end="DURATION:PT0M")):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "^timetable_ics_(invalid|empty)$"):
                timetable.import_ics(wb, text, replace_ics=True)
        self.assertFalse(wb.store.writes)

    def test_duration_ignores_alarm_and_respects_dst(self):
        with local_timezone("America/New_York"):
            self.assertEqual(slots(event("DTSTART:20260308T063000Z", "DURATION:PT1H",
                                         "BEGIN:VALARM\nDURATION:PT5M\nEND:VALARM")), [(7, "01:30", "03:30")])
        for value in ("PT0M", "PT16H", "-PT15M", "P1D", "PT", "PT" + "9" * 5000 + "H"):
            self.assertEqual(slots(event(end="DURATION:" + value)), [])

    def test_edit_preserves_notes_and_shifts_dates_with_weekday(self):
        wb = workbook()
        timetable.import_ics(wb, event(extra="RRULE:FREQ=WEEKLY;COUNT=3\nEXDATE:20261221T090000"))
        row, = wb.store.rows
        timetable.save_entry(wb, dict(id=row["id"], title="Lab", weekday=2, start_time="09:00", end_time="09:50"))
        edited, = wb.store.rows
        self.assertEqual((edited["source"], edited["note"]), ("manual", "Course notes"))
        self.assertEqual((edited["start_date"], edited["end_date"], edited["excluded_dates"]),
                         ("2026-12-15", "2026-12-29", ["2026-12-22"]))

    def test_stale_form_does_not_restore_deleted_one_off_as_weekly(self):
        wb = workbook()
        with self.assertRaisesRegex(ValueError, "timetable_invalid_entry"):
            timetable.save_entry(wb, timetable.parse_ics_timetable(event())[0])
        self.assertFalse(wb.store.writes)

    def test_course_code_suffix_is_significant(self):
        courses = [dict(scope="course_1", course="CS1234"), dict(scope="course_2", course="202609CS1234B")]
        row, = timetable.parse_ics_timetable(event().replace("CS1234", "CS 1234B"), courses)
        self.assertEqual(row["course_scope"], "course_2")
