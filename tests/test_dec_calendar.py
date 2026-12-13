"""Offline regressions using only synthetic task dictionaries."""
import datetime as dt
import unittest

from calendar_export import export_ics_bytes
from notifier import build_single_task_ics


DUE = 1796119200.0
SOURCE = '2026-12-10T10:00:00Z'


def unfolded(payload):
    return payload.decode('utf-8').replace('\r\n ', '').replace('\r\n\t', '')


class DecemberCalendarTests(unittest.TestCase):
    def task(self, **fields):
        return dict(dict(key='course_42/assignments/7', kind='canvas',
                         course='CS101', title='Synthetic homework',
                         source_due_at=SOURCE, status='todo'), **fields)

    def both_exports(self, task):
        return (export_ics_bytes({'tasks': [task]}), build_single_task_ics(task))

    def test_manual_creation_uses_due_epoch_in_single_export(self):
        task = self.task(kind='manual', source_due_at=None, due_epoch=DUE)
        raw = unfolded(build_single_task_ics(task))
        self.assertIn('DTSTART:20261201T100000Z\r\n', raw)
        self.assertIn('[个人计划]', raw)
        self.assertNotIn('[Canvas DDL]', raw)
        self.assertEqual(raw.count('BEGIN:VALARM'), 2)

    def test_personal_target_and_source_remain_separate(self):
        task = self.task(personal_due=DUE, personal_due_override=True,
                         deadline_authoritative=True)
        raw = unfolded(export_ics_bytes({'tasks': [task]}))
        official, personal = raw.split('BEGIN:VEVENT')[1:]
        self.assertIn('[Canvas DDL]', official)
        self.assertIn('DTEND:20261210T100000Z', official)
        self.assertIn('[个人计划]', personal)
        self.assertIn('DTEND:20261201T100000Z', personal)
        single = unfolded(build_single_task_ics(task))
        self.assertIn('[个人计划]', single)
        self.assertIn('DTSTART:20261201T100000Z', single)
        self.assertNotIn('[Canvas DDL]', single)

    def test_override_boolean_is_never_a_timestamp(self):
        for kind in ('canvas', 'manual'):
            task = self.task(kind=kind, personal_due=None,
                             personal_due_override=True, due_epoch=None)
            with self.subTest(kind=kind):
                self.assertNotIn('[个人计划]', unfolded(export_ics_bytes({'tasks': [task]})))
                with self.assertRaisesRegex(ValueError, 'invalid_calendar_time'):
                    build_single_task_ics(task)

    def test_explicit_source_null_does_not_revive_recorded_date(self):
        task = self.task(source_due_at=None, recorded_source_due_at=SOURCE,
                         source_due=DUE, due_at=SOURCE)
        self.assertNotIn('BEGIN:VEVENT', unfolded(export_ics_bytes({'tasks': [task]})))
        with self.assertRaisesRegex(ValueError, 'invalid_calendar_time'):
            build_single_task_ics(task)

    def test_current_source_epoch_precedes_historical_record(self):
        task = self.task(source_due=DUE, recorded_source_due_at=SOURCE)
        del task['source_due_at']
        batch, single = self.both_exports(task)
        self.assertIn('DTEND:20261201T100000Z', unfolded(batch))
        self.assertIn('DTSTART:20261201T100000Z', unfolded(single))

    def test_invalid_batch_row_does_not_break_valid_rows(self):
        tasks = [self.task(key='invalid', source_due_at=1e30), self.task()]
        raw = unfolded(export_ics_bytes({'tasks': tasks}, mode='official'))
        self.assertEqual(raw.count('BEGIN:VEVENT'), 1)
        self.assertIn('DTEND:20261210T100000Z', raw)

    def test_iso_personal_date_preserves_timezone(self):
        task = self.task(personal_due='2026-12-01T18:00:00+08:00')
        batch, single = self.both_exports(task)
        self.assertIn('DTEND:20261201T100000Z', unfolded(batch))
        self.assertIn('DTSTART:20261201T100000Z', unfolded(single))

    def test_source_aliases_when_primary_field_absent(self):
        for field, value in (('recorded_source_due_at', SOURCE), ('source_due', DUE)):
            task = self.task()
            del task['source_due_at']
            task[field] = value
            with self.subTest(field=field):
                batch, single = self.both_exports(task)
                self.assertIn('[Canvas DDL]', unfolded(batch))
                self.assertIn('[Canvas DDL]', unfolded(single))
                expected = dt.datetime.fromtimestamp(
                    DUE if field == 'source_due' else 1796896800, dt.timezone.utc
                ).strftime('%Y%m%dT%H%M%SZ')
                self.assertIn('DTEND:' + expected, unfolded(batch))
                self.assertIn('DTSTART:' + expected, unfolded(single))

    def test_unverified_official_date_is_labelled_as_reference(self):
        for payload in self.both_exports(self.task(deadline_authoritative=False)):
            raw = unfolded(payload)
            self.assertIn('[Canvas DDL]', raw)
            self.assertIn('Canvas 记录截止参考', raw)
            self.assertNotIn('Canvas 已核实截止', raw)

    def test_no_date_does_not_fabricate_an_hour_from_now(self):
        for task in (self.task(source_due_at=None), self.task(kind='manual',
                     source_due_at=None, due_epoch=None)):
            with self.subTest(kind=task['kind']):
                with self.assertRaisesRegex(ValueError, 'invalid_calendar_time'):
                    build_single_task_ics(task)

    def test_invalid_times_skip_batch_event_and_reject_single(self):
        values = (True, False, 0, -1, float('nan'), float('inf'), 1e30,
                  10 ** 400, 'invalid', '2026-02-30T12:00:00Z')
        for field in ('personal_due', 'source_due_at'):
            for value in values:
                task = self.task(**{field: value})
                with self.subTest(field=field, value=str(value)[:30]):
                    mode = 'personal' if field == 'personal_due' else 'official'
                    raw = export_ics_bytes({'tasks': [task]}, mode=mode)
                    self.assertNotIn(b'BEGIN:VEVENT', raw)
                    with self.assertRaisesRegex(ValueError, 'invalid_calendar_time'):
                        build_single_task_ics(task)

    def test_single_end_date_must_be_representable(self):
        with self.assertRaisesRegex(ValueError, 'invalid_calendar_time'):
            build_single_task_ics(self.task(personal_due='9999-12-31T23:59:59Z'))

    def test_chinese_and_emoji_lines_fold_on_utf8_boundaries(self):
        title = '中文🙂作业' * 30
        note = '第一行\r第二行\n第三行,分号;反斜杠\\' * 20
        task = self.task(title=title, note=note, personal_due=DUE)
        for payload in self.both_exports(task):
            with self.subTest(single=b'VALARM' in payload):
                self.assertTrue(payload.endswith(b'\r\n'))
                physical = payload.split(b'\r\n')
                self.assertLessEqual(max(map(len, physical)), 75)
                for line in physical:
                    line.decode('utf-8')
                raw = unfolded(payload)
                self.assertIn(title, raw)
                self.assertIn('第一行\\n第二行\\n第三行\\,分号\\;反斜杠\\\\', raw)
                note_line = next(line for line in raw.split('\r\n')
                                 if line.startswith('DESCRIPTION:') and '备注:' in line)
                expected_note = note.replace('\r', '\n').replace('\\', '\\\\')
                expected_note = expected_note.replace('\n', '\\n').replace(',', '\\,').replace(';', '\\;')
                self.assertTrue(note_line.endswith(expected_note))
                self.assertNotIn('\n', raw.replace('\r\n', ''))
                self.assertNotIn('\r', raw.replace('\r\n', ''))

    def test_sensitive_and_injected_urls_are_omitted(self):
        urls = (
            'https://user:synthetic-password@lms.invalid/assignment',
            'https://lms.invalid/a?access_token=SYNTHETIC',
            'https://lms.invalid/a?%61pi_key=SYNTHETIC',
            'https://lms.invalid/a?X-Amz-Signature=SYNTHETIC',
            'https://lms.invalid/a?verifier=SYNTHETIC',
            'https://lms.invalid/a#access_token=SYNTHETIC',
            'https://lms.invalid/a\r\nSUMMARY:INJECTED',
            'https:///missing-host',
            'file:///synthetic/config.json',
        )
        for url in urls:
            for payload in self.both_exports(self.task(source=url, personal_due=DUE)):
                with self.subTest(url=url, single=b'VALARM' in payload):
                    raw = unfolded(payload)
                    self.assertNotIn('URL:', raw)
                    self.assertNotIn('SYNTHETIC', raw)
                    self.assertNotIn('synthetic-password', raw)
                    self.assertNotIn('INJECTED', raw)

    def test_ordinary_url_survives_both_exports(self):
        url = 'https://lms.invalid/courses/42/assignments/7?view=student#details'
        for payload in self.both_exports(self.task(source=url, personal_due=DUE)):
            self.assertIn('URL:' + url + '\r\n', unfolded(payload))

    def test_long_ordinary_url_is_folded_without_changing_it(self):
        url = 'https://lms.invalid/assignments/7?view=' + 'student' * 40
        for payload in self.both_exports(self.task(source=url, personal_due=DUE)):
            self.assertLessEqual(max(map(len, payload.split(b'\r\n'))), 75)
            self.assertIn('URL:' + url + '\r\n', unfolded(payload))

    def test_personal_note_does_not_enter_official_batch(self):
        task = self.task(personal_due=DUE, note='SYNTHETIC_PERSONAL_NOTE')
        raw = unfolded(export_ics_bytes({'tasks': [task]}, mode='official'))
        self.assertNotIn('SYNTHETIC_PERSONAL_NOTE', raw)
        self.assertNotIn('[个人计划]', raw)

    def test_single_uid_is_stable_and_distinguishes_personal_from_source(self):
        def uid(task):
            return next(line for line in unfolded(build_single_task_ics(task)).split('\r\n')
                        if line.startswith('UID:'))
        original = uid(self.task())
        self.assertEqual(original, uid(self.task(source_due_at='2026-12-11T10:00:00Z')))
        self.assertNotEqual(original, uid(self.task(personal_due=DUE)))


if __name__ == '__main__':
    unittest.main()
