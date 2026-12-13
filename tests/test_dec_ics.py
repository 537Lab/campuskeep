"""Offline regressions for weekly ICS parsing; all events are synthetic."""

from contextlib import contextmanager
import os
import time
import unittest
from unittest.mock import patch

import timetable
from test_timetable_import import calendar, entry, workbook


@contextmanager
def local_timezone(name):
    try:
        with patch.dict(os.environ, {"TZ": name}):
            time.tzset()
            yield
    finally:
        time.tzset()


def event(start="DTSTART:20261214T090000", end="DTEND:20261214T095000", extra=""):
    return "\n".join([
        "BEGIN:VCALENDAR", "BEGIN:VEVENT", "SUMMARY:CS1234 Lecture",
        start, end, "LOCATION:Room A", "DESCRIPTION:Course notes",
        extra, "END:VEVENT", "END:VCALENDAR",
    ])


def slots(text):
    return [(row["weekday"], row["start_time"], row["end_time"])
            for row in timetable.parse_ics_timetable(text)]


class DecICSParserTests(unittest.TestCase):
    def test_named_timezone_and_quoted_parameter(self):
        with local_timezone("UTC"):
            for tzid in ("Asia/Shanghai", '"Asia/Shanghai"'):
                with self.subTest(tzid=tzid):
                    self.assertEqual(slots(event(
                        f"DTSTART;TZID={tzid}:20261214T090000",
                        f"DTEND;TZID={tzid}:20261214T095000",
                    )), [(1, "01:00", "01:50")])

    def test_timezone_uses_event_date_including_dst(self):
        with local_timezone("UTC"):
            for month, expected in (("01", "14:00"), ("07", "13:00")):
                with self.subTest(month=month):
                    rows = timetable.parse_ics_timetable(event(
                        f"DTSTART;TZID=America/New_York:2026{month}13T090000",
                        f"DTEND;TZID=America/New_York:2026{month}13T095000",
                    ))
                    self.assertEqual(rows[0]["start_time"], expected)

    def test_local_dst_uses_event_date_instead_of_current_offset(self):
        with local_timezone("America/New_York"):
            for month, expected in (("01", "09:00"), ("07", "10:00")):
                with self.subTest(month=month):
                    rows = timetable.parse_ics_timetable(event(
                        f"DTSTART:2026{month}13T140000Z",
                        f"DTEND:2026{month}13T145000Z",
                    ))
                    self.assertEqual(rows[0]["start_time"], expected)

    def test_each_endpoint_uses_its_own_timezone(self):
        with local_timezone("UTC"):
            self.assertEqual(slots(event(
                "DTSTART;TZID=Asia/Shanghai:20261214T090000",
                "DTEND;TZID=Asia/Tokyo:20261214T110000",
            )), [(1, "01:00", "02:00")])

    def test_local_dst_transition_and_local_day_determine_slot(self):
        with local_timezone("America/New_York"):
            self.assertEqual(slots(event(
                "DTSTART:20260308T063000Z", "DTEND:20260308T073000Z",
            )), [(7, "01:30", "03:30")])
        with local_timezone("Asia/Shanghai"):
            # A source midnight crossing still fits into one local day.
            self.assertEqual(slots(event(
                "DTSTART:20261213T233000Z", "DTEND:20261214T003000Z",
            )), [(1, "07:30", "08:30")])

    def test_unsupported_timezone_rejects_import_without_writing(self):
        for prop in ("DTSTART", "DTEND"):
            with self.subTest(prop=prop), local_timezone("UTC"):
                wb = workbook([entry(900)])
                text = event().replace(f"{prop}:", f"{prop};TZID=Campus/Unknown:")
                with self.assertRaisesRegex(ValueError, "^timetable_ics_invalid$"):
                    timetable.import_ics(wb, text)
                self.assertEqual(wb.store.rows, [entry(900)])
                self.assertEqual(wb.store.writes, [])

    def test_custom_vtimezone_is_rejected_instead_of_treated_as_local(self):
        text = event("DTSTART;TZID=Campus/Custom:20261214T090000",
                     "DTEND;TZID=Campus/Custom:20261214T095000")
        text = text.replace("BEGIN:VEVENT", "\n".join([
            "BEGIN:VTIMEZONE", "TZID:Campus/Custom", "BEGIN:STANDARD",
            "DTSTART:19700101T000000", "TZOFFSETFROM:+0800",
            "TZOFFSETTO:+0800", "END:STANDARD", "END:VTIMEZONE",
            "BEGIN:VEVENT",
        ]))
        with local_timezone("UTC"):
            with self.assertRaisesRegex(ValueError, "^timetable_ics_invalid$"):
                timetable.parse_ics_timetable(text)

    def test_invalid_start_dates_do_not_abort_valid_events(self):
        with local_timezone("UTC"):
            for raw in ("20260230T090000", "20261314T090000",
                        "20261214T250000Z", "00001214T090000"):
                with self.subTest(raw=raw):
                    text = event(start=f"DTSTART:{raw}") + "\n" + calendar([0])
                    self.assertEqual([r["title"] for r in timetable.parse_ics_timetable(text)],
                                     ["Course 0000"])

    def test_invalid_explicit_end_is_not_replaced_by_fifty_minutes(self):
        with local_timezone("UTC"):
            for raw in ("20260230T095000", "bad", "20261214T080000",
                        "20261214T090000", "20261214"):
                with self.subTest(raw=raw):
                    self.assertEqual(slots(event(end=f"DTEND:{raw}")), [])

    def test_missing_end_retains_fifty_minute_default(self):
        with local_timezone("UTC"):
            self.assertEqual(slots(event(end="")), [(1, "09:00", "09:50")])

    def test_missing_end_at_date_limit_does_not_abort_valid_events(self):
        with local_timezone("UTC"):
            text = event("DTSTART:99991231T233000", end="") + "\n" + calendar([0])
            self.assertEqual([r["title"] for r in timetable.parse_ics_timetable(text)],
                             ["Course 0000"])

    def test_all_day_events_remain_outside_weekly_time_slots(self):
        with local_timezone("UTC"):
            self.assertEqual(slots(event("DTSTART;VALUE=DATE:20261214",
                                         "DTEND;VALUE=DATE:20261215")), [])

    def test_multiday_end_is_not_misrepresented_as_same_day(self):
        with local_timezone("UTC"):
            for raw in ("20261215T100000", "20261221T095000"):
                with self.subTest(raw=raw):
                    self.assertEqual(slots(event(end=f"DTEND:{raw}")), [])
            self.assertEqual(slots(event("DTSTART:20261214T233000",
                                         "DTEND:20261215T003000")), [])

    def test_utc_byday_shifts_forward_and_wraps_week(self):
        with local_timezone("Asia/Shanghai"):
            self.assertEqual(slots(event(
                "DTSTART:20261213T233000Z", "DTEND:20261214T003000Z",
                "RRULE:FREQ=WEEKLY;BYDAY=SU,TU",
            )), [(1, "07:30", "08:30"), (3, "07:30", "08:30")])

    def test_named_timezone_byday_shifts_backward_and_wraps_week(self):
        with local_timezone("UTC"):
            self.assertEqual(slots(event(
                "DTSTART;TZID=Asia/Shanghai:20261214T003000",
                "DTEND;TZID=Asia/Shanghai:20261214T013000",
                "RRULE:FREQ=WEEKLY;BYDAY=MO,WE",
            )), [(2, "16:30", "17:30"), (7, "16:30", "17:30")])

    def test_byday_shift_can_be_two_days(self):
        with local_timezone("Etc/GMT+12"):
            self.assertEqual(slots(event(
                "DTSTART;TZID=Pacific/Kiritimati:20261214T003000",
                "DTEND;TZID=Pacific/Kiritimati:20261214T013000",
                "RRULE:FREQ=WEEKLY;BYDAY=MO",
            )), [(6, "22:30", "23:30")])

    def test_nested_alarm_properties_do_not_overwrite_course(self):
        alarm = "\n".join([
            "BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-PT15M",
            "SUMMARY:Reminder", "DESCRIPTION:Alarm body", "LOCATION:Alarm room",
            "DTSTART:20261216T140000", "DTEND:20261216T150000",
            "RRULE:FREQ=WEEKLY;BYDAY=WE", "END:VALARM",
            "BEGIN:VALARM", "DESCRIPTION:Second alarm", "END:VALARM",
        ])
        with local_timezone("UTC"):
            rows = timetable.parse_ics_timetable(event(extra=alarm),
                courses=[{"scope": "course_123", "course": "CS1234"}])
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual((row["title"], row["note"], row["location"], row["course_scope"]),
                             ("CS1234 Lecture", "Course notes", "Room A", "course_123"))
            self.assertEqual((row["weekday"], row["start_time"], row["end_time"]),
                             (1, "09:00", "09:50"))

    def test_parent_properties_after_nested_alarm_are_read(self):
        with local_timezone("UTC"):
            text = event(extra="BEGIN:VALARM\nDESCRIPTION:Alarm\nEND:VALARM\nLOCATION:Room B")
            self.assertEqual(timetable.parse_ics_timetable(text)[0]["location"], "Room B")

    def test_floating_rules_stay_fixed_weekly_templates(self):
        with local_timezone("Asia/Shanghai"):
            self.assertEqual(slots(event(extra=
                "RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=8;BYDAY=MO,WE,MO\n"
                "EXDATE:20261214T090000"
            )), [(1, "09:00", "09:50"), (3, "09:00", "09:50")])


if __name__ == "__main__":
    unittest.main()
