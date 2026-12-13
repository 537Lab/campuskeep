"""Synthetic news regressions. Run with an isolated HOME and config."""
import copy
import datetime as dt
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from announcement_time import temporal
from change_feed import coalesce, feed, notify_changes, project as change
from news_timeline import build_timeline
from product_experience import action, project


class News(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            create table objects(scope,kind,id,body,last_seen);
            create table changes(run,scope,kind,id,event,before,after);
            create table observation_times(run,scope,kind,observed_at);
        ''')
        self.key = 'course_1/announcements/1'
        self.a = {'title': 'Notice', 'message': 'A'}
        self.b = dict(self.a, message='B')
        self.item = dict(key=self.key, kind='announcements', title='Notice', text='B')
        self.settings = {}
        self.wb = SimpleNamespace(store=SimpleNamespace(
            setting=lambda key, default=None: self.settings.get(key, default),
            set_setting=lambda key, value: self.settings.__setitem__(key, value)))
        import threading
        self.wb.lock = threading.RLock()

    def record(self, run, event, before, after, kind='announcements'):
        self.db.execute('insert into changes values(?,?,?,?,?,?,?)',
                        (run, 'course_1', kind, '1', event,
                         json.dumps(before) if before is not None else None,
                         json.dumps(after) if after is not None else None))

    def timeline(self, item=None, seen=None):
        return build_timeline(self.db, [item or self.item], [], seen)[0]

    def activities(self, announcements, changes=(), timeline=(), tasks=()):
        view = dict(announcements=announcements, recent_changes=list(changes),
                    news_timeline=list(timeline), tasks=list(tasks))
        project(self.wb, view)
        return view['activities']

    def test_no_publication_never_falls_back_to_creation(self):
        created = '2026-10-01T00:00:00Z'
        self.db.execute('insert into objects values(?,?,?,?,?)',
                        ('course_1', 'announcements', '1', json.dumps(dict(self.a, created_at=created)), created))
        row = self.timeline(dict(self.item, published_at=created))
        self.assertIsNone(row['published_at'])
        self.assertIsNone(self.activities([dict(self.item, published_at=created)], timeline=[row])[0]['activity_time'])

    def test_explicit_unknown_publication_prevents_year_inference(self):
        now = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc).timestamp()
        row = dict(source_published_at=None, published_at='2026-10-01T00:00:00Z',
                   title='Exam on October 12', text='')
        result = temporal(row, now)
        self.assertEqual(result['temporal_status'], 'UNKNOWN')
        self.assertTrue(result['date_uncertain'])
        self.assertEqual(result['event_mentions'], [])

    def test_legacy_explicit_publication_still_infers_year(self):
        now = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc).timestamp()
        result = temporal(dict(published_at='2026-10-01T00:00:00Z', title='Exam on October 12'), now)
        self.assertEqual(result['temporal_status'], 'ENDED')

    def test_activities_sort_by_instant_and_put_unknown_last(self):
        items = [dict(self.item, key='older', source_published_at='2026-10-21T10:00:00+08:00'),
                 dict(self.item, key='newer', source_published_at='2026-10-21T03:00:00Z'),
                 dict(self.item, key='unknown', source_published_at=None)]
        self.assertEqual([r['key'] for r in self.activities(items)], ['newer', 'older', 'unknown'])

    def test_latest_change_and_due_diff_use_instant(self):
        task = dict(key='course_1/assignments/1', title='Work')
        newer = dict(id='new', key=task['key'], kind='assignments', event='updated',
                     at='2026-10-21T03:00:00Z', labels=['截止日期变化'], read=True,
                     changed_fields=['due_at'], date_before='old', date_after='new')
        older = dict(newer, id='old', at='2026-10-21T10:00:00+08:00', date_after='old')
        row = self.activities([], [newer, older], tasks=[task])[0]
        self.assertEqual(row['changed_at'], newer['at'])
        self.assertEqual(row['date_after'], 'new')

    def test_coalesce_selects_latest_instant(self):
        old = dict(change('course_1', 'announcements', '1', 'updated', self.a, self.b),
                   observed_at='2026-10-21T10:00:00+08:00')
        new = dict(change('course_1', 'announcements', '1', 'updated', self.b, self.a),
                   observed_at='2026-10-21T03:00:00Z')
        row = coalesce([old, new])[0]
        self.assertEqual(row['id'], new['id'])
        self.assertEqual(row['event_ids'], [new['id'], old['id']])

    def test_coalesced_cards_are_latest_first(self):
        old = dict(change('course_1', 'announcements', '1', 'new', {}, self.a),
                   observed_at='2026-10-21T10:00:00+08:00')
        new = dict(change('course_1', 'announcements', '2', 'new', {}, self.a),
                   observed_at='2026-10-21T03:00:00Z')
        self.assertEqual([r['id'] for r in coalesce([old, new])], [new['id'], old['id']])

    def test_coalesced_notice_keeps_current_publication_even_when_cleared(self):
        old_body = dict(self.a, posted_at='2026-09-01T00:00:00Z')
        for posted in ('2026-10-01T00:00:00Z', None):
            with self.subTest(posted=posted):
                old = dict(change('course_1', 'announcements', '1', 'new', {}, old_body),
                           observed_at='2026-10-01T00:00:00Z')
                new = dict(change('course_1', 'announcements', '1', 'updated', old_body,
                                  dict(self.b, posted_at=posted)), observed_at='2026-10-02T00:00:00Z')
                self.assertEqual(coalesce([old, new])[0]['published_at'], posted)

    def test_notification_uses_latest_due_and_target(self):
        old = change('course_1', 'assignments', '1', 'updated',
                     {'name': 'Work', 'due_at': '2026-11-01T00:00:00Z', 'points_possible': 5},
                     {'name': 'Work', 'due_at': '2026-11-02T00:00:00Z', 'points_possible': 5})
        old.update(observed_at='2026-10-21T10:00:00+08:00', course='DEMO1001')
        new = change('course_1', 'assignments', '1', 'updated', old['after'],
                     dict(old['after'], due_at='2026-11-03T00:00:00Z'))
        new.update(observed_at='2026-10-21T03:00:00Z', course='DEMO1001')
        with patch('change_feed.feed', return_value=coalesce([old, new])), patch('change_feed.enqueue') as enqueue:
            notify_changes(self.root, ['run'])
        self.assertIn('2026-11-03', enqueue.call_args.args[2])
        self.assertEqual(enqueue.call_args.args[3], 'news?event=' + new['id'])

    def seed_recurrence(self):
        for day, before, after in [(1, self.a, self.b), (2, self.b, self.a), (3, self.a, self.b)]:
            self.record(f'2026-10-0{day}T00:00:00Z', 'updated', before, after)

    def test_recurring_edits_keep_distinct_read_ids(self):
        self.seed_recurrence()
        old_id = change('course_1', 'announcements', '1', 'updated', self.a, self.b)['id']
        other_id = change('course_1', 'announcements', '1', 'updated', self.b, self.a)['id']
        row = self.timeline(seen={old_id, other_id})
        self.assertEqual(len(row['event_ids']), 3)
        self.assertFalse(row['read'])
        self.assertEqual((row['read_count'], row['unread_count']), (2, 1))
        self.assertTrue(self.timeline(seen=set(row['event_ids']))['read'])

    def test_feed_recurrence_and_timeline_ids_agree_across_windows(self):
        self.seed_recurrence()
        all_rows = feed(self.root, runs=['2026-10-01T00:00:00Z', '2026-10-02T00:00:00Z',
                                         '2026-10-03T00:00:00Z'], connection=self.db)
        row = all_rows[0]
        self.assertEqual(row['change_count'], 3)
        self.assertEqual(set(row['event_ids']), set(self.timeline(seen=set())['event_ids']))
        recent = feed(self.root, runs=['2026-10-03T00:00:00Z'], connection=self.db)[0]
        self.assertEqual(recent['id'], row['id'])
        self.assertNotEqual(recent['id'], change('course_1', 'announcements', '1', 'updated', self.a, self.b)['id'])

    def test_same_run_alias_is_one_read_event(self):
        self.record('2026-10-01T00:00:00Z', 'new', None, self.a)
        self.record('2026-10-01T00:00:00Z', 'new', None, self.a, kind='announcement_1')
        row = feed(self.root, runs=['2026-10-01T00:00:00Z'], connection=self.db)[0]
        self.assertEqual(row['change_count'], 1)
        self.assertEqual(self.timeline(seen=set())['event_ids'], row['event_ids'])

    def test_file_endpoint_alias_discovery_is_one_event_across_runs(self):
        self.record('2026-10-01T00:00:00Z', 'new', None, {'filename': 'notes.pdf'}, kind='files')
        self.record('2026-10-02T00:00:00Z', 'new', None, {'filename': 'notes.pdf'}, kind='referenced_file_1')
        row = feed(self.root, runs=['2026-10-01T00:00:00Z', '2026-10-02T00:00:00Z'], connection=self.db)[0]
        self.assertEqual(row['change_count'], 1)

    def test_same_update_from_endpoint_alias_is_one_event(self):
        self.record('2026-10-01T00:00:00Z', 'updated', self.a, self.b)
        self.record('2026-10-02T00:00:00Z', 'updated', self.a, self.b, kind='announcement_1')
        row = feed(self.root, runs=['2026-10-01T00:00:00Z', '2026-10-02T00:00:00Z'], connection=self.db)[0]
        self.assertEqual(row['change_count'], 1)
        self.assertEqual(self.timeline(seen=set())['event_ids'], row['event_ids'])

    def test_undated_history_still_supplies_read_evidence(self):
        self.record('legacy-run', 'new', None, self.a)
        row = self.timeline(seen=set())
        self.assertFalse(row['read'])
        self.assertEqual(len(row['event_ids']), 1)
        self.assertIsNone(row['first_seen_at'])

    def test_feed_cutoff_compares_instants(self):
        now = dt.datetime(2026, 10, 2, tzinfo=dt.timezone.utc).timestamp()
        self.record('2026-10-01T01:00:00+08:00', 'new', None, self.a)
        with patch('change_feed.time.time', return_value=now):
            self.assertEqual(feed(self.root, days=1, connection=self.db), [])

    def test_announcement_merge_is_one_card_with_current_content(self):
        event = change('course_1', 'announcements', '1', 'updated', self.a, self.b)
        row = build_timeline(self.db, [dict(self.item, title='Current')],
                             [dict(event, events=[event], event_ids=[event['id']], read=True)])[0]
        self.assertEqual(row['title'], 'Current')
        self.assertEqual(row['event_ids'], [event['id']])
        self.assertTrue(row['read'])

    def test_read_action_survives_projection_and_reopens_for_new_edit(self):
        view = dict(announcements=[self.item], tasks=[], recent_changes=[
            dict(id='edit-1', key=self.key, kind='announcements', event='updated',
                 labels=['公告正文修改'], at='2026-10-01T00:00:00Z', read=False)])
        original = copy.deepcopy(view)
        self.wb.overview = lambda: view
        project(self.wb, view)
        action(self.wb, dict(action='activity_read', key=self.key, read=True))
        project(self.wb, view)
        self.assertTrue(view['activities'][0]['read'])
        view['recent_changes'].append(dict(view['recent_changes'][0], id='edit-2', at='2026-10-02T00:00:00Z'))
        project(self.wb, view)
        self.assertFalse(view['activities'][0]['read'])
        self.assertEqual(view['announcements'], original['announcements'])

    def test_saved_read_reopens_when_timeline_gets_another_event(self):
        timeline = dict(self.item, event_ids=['one'], read=False)
        view = dict(announcements=[self.item], news_timeline=[timeline], tasks=[])
        self.wb.overview = lambda: view
        project(self.wb, view)
        action(self.wb, dict(action='activity_read', key=self.key, read=True))
        project(self.wb, view)
        self.assertTrue(view['activities'][0]['read'])
        timeline['event_ids'].append('two')
        project(self.wb, view)
        self.assertFalse(view['activities'][0]['read'])


if __name__ == '__main__':
    unittest.main()
