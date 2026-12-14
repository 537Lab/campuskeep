"""Weekly rules in source time, displayed in local time."""
import unittest

import timetable
from test_dec_ics import event, local_timezone
from test_timetable_import import workbook


class ICSDateTests(unittest.TestCase):
    def test_split_count_before_exclusions(self):
        text = event(extra="RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=WE,MO;COUNT=3\n"
                           "EXDATE:20261214T100000,20261228T090000")
        mon, wed = timetable.parse_ics_timetable(text)
        self.assertEqual((mon["start_date"], mon["end_date"], mon["interval_weeks"]),
                         ("2026-12-14", "2026-12-28", 2))
        self.assertEqual(mon["excluded_dates"], ["2026-12-28"])
        self.assertEqual(wed["start_date"], wed["end_date"])
        self.assertNotIn("excluded_dates", wed)

    def test_week_start_and_short_count(self):
        text = event(extra="RRULE:FREQ=WEEKLY;INTERVAL=2;WKST=SU;BYDAY=SU,MO;COUNT=2")
        self.assertEqual([r["start_date"] for r in timetable.parse_ics_timetable(text)],
                         ["2026-12-14", "2026-12-27"])
        self.assertEqual(len(timetable.parse_ics_timetable(text.replace("COUNT=2", "COUNT=1"))), 1)

    def test_until_uses_source_timezone_and_includes_exact_start(self):
        with local_timezone("Asia/Hong_Kong"):
            for until, last in (("20261220T232959Z", "2026-12-14"), ("20261220T233000Z", "2026-12-21")):
                text = event("DTSTART:20261213T233000Z", "DURATION:PT1H",
                             "RRULE:FREQ=WEEKLY;UNTIL=" + until)
                row, = timetable.parse_ics_timetable(text)
                self.assertEqual((row["start_date"], row["end_date"]), ("2026-12-14", last))

    def test_dst_changes_local_weekday(self):
        with local_timezone("America/New_York"):
            rows = timetable.parse_ics_timetable(event("DTSTART:20260302T043000Z", "DURATION:PT20M",
                                                        "RRULE:FREQ=WEEKLY;COUNT=3"))
        self.assertEqual([(r["weekday"], r["start_time"], r["end_date"]) for r in rows],
                         [(1, "00:30", "2026-03-16"), (7, "23:30", "2026-03-01")])

    def test_move_and_cancel_before_master(self):
        master = event(end="DTEND:20261214T103000", extra="UID:L\nRRULE:FREQ=WEEKLY;COUNT=4")
        changes = ("BEGIN:VEVENT\nUID:L\nRECURRENCE-ID:20261221T090000\nSTATUS:CANCELLED\nEND:VEVENT\n"
                   "BEGIN:VEVENT\nUID:L\nRECURRENCE-ID:20261228T090000\nDTSTART:20261229T140000\nEND:VEVENT\n")
        original, moved = timetable.parse_ics_timetable(master.replace("BEGIN:VEVENT", changes + "BEGIN:VEVENT"))
        self.assertEqual(original["excluded_dates"], ["2026-12-21", "2026-12-28"])
        self.assertEqual((moved["title"], moved["end_time"]), (original["title"], "15:30"))
        self.assertEqual(moved["start_date"], moved["end_date"])

    def test_one_off_dates_survive_reimport(self):
        wb = workbook()
        text = event() + "\n" + event().replace("20261214", "20261221")
        timetable.import_ics(wb, text)
        self.assertEqual(timetable.import_ics(wb, text)["imported"], 0)
        self.assertEqual([r["start_date"] for r in wb.store.rows], ["2026-12-14", "2026-12-21"])
        self.assertEqual(len(wb.store.writes), 1)

    def test_distinct_rooms_and_fully_cancelled_series(self):
        text = event() + "\n" + event().replace("Room A", "Room B")
        wb = workbook()
        timetable.import_ics(wb, text)
        self.assertEqual([r["location"] for r in wb.store.rows], ["Room A", "Room B"])
        cancelled = event(extra="RRULE:FREQ=WEEKLY;COUNT=1\nEXDATE:20261214T090000")
        with self.assertRaisesRegex(ValueError, "^timetable_ics_empty$"):
            timetable.import_ics(wb, cancelled, replace_ics=True)
        self.assertEqual(len(wb.store.writes), 1)

    def test_bad_rules_reject_whole_batch(self):
        wb = workbook()
        for tail in ("COUNT=0", "COUNT=9999999999", "BYDAY=XX", "BYMONTH=12", "UNTIL=20260231",
                     "INTERVAL=-2", "COUNT=1;COUNT=2", "COUNT=2;UNTIL=20261231"):
            with self.subTest(tail=tail), self.assertRaisesRegex(ValueError, "^timetable_ics_invalid$"):
                timetable.import_ics(wb, event() + "\n" + event(extra="RRULE:FREQ=WEEKLY;" + tail))
        self.assertFalse(wb.store.writes)
