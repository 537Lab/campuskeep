"""Synthetic temporal regression contracts; no credentials or service."""
import json
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from news_timeline import build_timeline, source_times


class Timeline(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.executescript('''create table objects(scope,kind,id,body,last_seen);
            create table changes(run,scope,kind,id,event,before,after);
            create table observation_times(run,scope,kind,observed_at);''')
        self.body = {'title': 'Synthetic', 'message': 'Original',
                     'posted_at': '2026-09-01T09:00:00+08:00',
                     'created_at': '2026-08-31T00:00:00Z',
                     'updated_at': '2026-10-11T08:00:00Z'}
        self.c.execute('insert into objects values(?,?,?,?,?)',
                       ('course_1', 'announcements', '1', json.dumps(self.body), '2026-10-13T03:00:00Z'))
    def change(self, run, event, before, after):
        self.c.execute('insert into changes values(?,?,?,?,?,?,?)',
                       (run, 'course_1', 'announcements', '1', event, json.dumps(before), json.dumps(after)))
    def test_distinct_clocks_and_full_history_discovery(self):
        self.change('2026-09-03T00:00:00Z', 'new', None, self.body)
        self.change('2026-10-11T00:00:00Z', 'updated', self.body, dict(self.body, message='Changed'))
        self.c.execute('insert into observation_times values(?,?,?,?)',
                       ('2026-09-03T00:00:00Z', 'course_1', 'announcements', '2026-09-03T00:03:00Z'))
        t = source_times(self.c)['course_1/announcements/1']
        self.assertEqual(t['first_seen_at'], '2026-09-03T00:03:00Z')
        self.assertEqual(t['source_published_at'], self.body['posted_at'])
        self.assertEqual(t['source_updated_at'], self.body['updated_at'])
        self.assertEqual(t['last_observed_at'], '2026-10-13T03:00:00Z')
        self.assertEqual(t['confirmed_content_change_at'], '2026-10-11T00:00:00Z')
        self.assertEqual(t['content_change_basis'], 'run_started_at_fallback')
    def test_visibility_metadata_and_incomparable_records_are_not_content_changes(self):
        self.change('2026-10-01T00:00:00Z', 'updated', self.body, dict(self.body, updated_at='2026-10-02T00:00:00Z'))
        self.change('2026-10-03T00:00:00Z', 'updated', self.body, dict(self.body, published=False))
        self.change('2026-10-04T00:00:00Z', 'updated', {}, self.body)
        self.assertNotIn('confirmed_content_change_at', source_times(self.c)['course_1/announcements/1'])
    def test_created_and_last_observed_never_become_publication_or_discovery(self):
        self.c.execute('update objects set body=?', (json.dumps({'created_at': self.body['created_at']}),))
        t = source_times(self.c)['course_1/announcements/1']
        self.assertIsNone(t['source_published_at'])
        self.assertNotIn('first_seen_at', t)
    def test_merge_preserves_events_and_never_creates_unread(self):
        item = {'key': 'course_1/announcements/1', 'kind': 'announcements', 'title': 'Current'}
        e = {'id': 'same-event', 'key': item['key'], 'events': [{'id': 'same-event'}], 'event_ids': ['same-event'], 'read': True}
        rows = build_timeline(self.c, [item], [e, e])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['event_ids'], ['same-event'])
        self.assertTrue(rows[0]['read'])
        self.assertIsNone(build_timeline(self.c, [item], [])[0]['read'])
    def test_invalid_object_body_rejected(self):
        self.c.execute('update objects set body=?', ('[]',))
        with self.assertRaises(ValueError): source_times(self.c)

    def test_old_announcement_read_state_uses_entire_history(self):
        self.change('2026-09-03T00:00:00Z', 'new', None, self.body)
        item = {'key': 'course_1/announcements/1', 'kind': 'announcements', 'title': 'Old'}
        row = build_timeline(self.c, [item], [], set())[0]
        self.assertFalse(row['read'])
        self.assertEqual(len(row['event_ids']), 1)
        self.assertEqual(row['events'], [])
        self.assertTrue(build_timeline(self.c, [item], [], set(row['event_ids']))[0]['read'])
