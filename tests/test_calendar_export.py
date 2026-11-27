"""Tests for RFC 5545 academic calendar (.ics) export."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from calendar_export import export_ics_bytes


class CalendarExportTests(unittest.TestCase):
    def setUp(self):
        self.overview = {
            'tasks': [
                {
                    'key': 'course_1/assignments/101',
                    'kind': 'canvas',
                    'course': 'CS101',
                    'title': 'Lab 1, SQL; Joins\nFinal',
                    'source_due_at': '2026-12-01T15:59:00Z',
                    'deadline_authoritative': True,
                    'personal_due': 1796032800.0,
                    'status': 'doing',
                    'note': 'Check index, test edge cases',
                    'task_view': {'canvas_label': '未提交'},
                    'source': 'https://canvas.example.edu/courses/1/assignments/101',
                },
                {
                    'key': 'manual/abc',
                    'kind': 'manual',
                    'course': '个人',
                    'title': 'Review lecture notes',
                    'due_epoch': 1796119200.0,
                    'status': 'todo',
                    'note': '',
                },
            ]
        }

    def test_both_modes_and_crlf_escaping(self):
        raw = export_ics_bytes(self.overview, mode='both').decode('utf-8')
        self.assertIn('BEGIN:VCALENDAR\r\n', raw)
        self.assertIn('END:VCALENDAR\r\n', raw)
        self.assertIn('[Canvas DDL] CS101 · Lab 1\\, SQL\\; Joins\\nFinal', raw)
        self.assertIn('[个人计划] CS101 · Lab 1\\, SQL\\; Joins\\nFinal', raw)
        self.assertIn('[个人计划] 个人 · Review lecture notes', raw)
        self.assertNotIn('canvas_token', raw.lower())

    def test_official_only_and_personal_only_separation(self):
        official = export_ics_bytes(self.overview, mode='official').decode('utf-8')
        self.assertIn('[Canvas DDL]', official)
        self.assertNotIn('[个人计划]', official)

        personal = export_ics_bytes(self.overview, mode='personal').decode('utf-8')
        self.assertIn('[个人计划]', personal)
        self.assertNotIn('[Canvas DDL]', personal)

    def test_invalid_mode_rejected(self):
        with self.assertRaises(ValueError):
            export_ics_bytes(self.overview, mode='invalid')


if __name__ == '__main__':
    unittest.main()
