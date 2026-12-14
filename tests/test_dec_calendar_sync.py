"""Synthetic desktop responses against disposable SQLite stores."""
import json
import threading
from types import SimpleNamespace

from desktop_sync import DesktopSync
from test_dec_sync import OLD, OfflineCase, SyntheticClient
from workbench_store import Store


class CalendarSync(OfflineCase):
    def setUp(self):
        super().setUp()
        self.desktop = DesktopSync(SimpleNamespace(root=self.root, lock=threading.RLock(), store=Store(self.root)))
        self.desktop.wb.store.set_setting('desktop_selected_courses', [1, 2])
        self.desktop.save({'last_live_success_at': OLD, 'last_success_at': OLD})
        self.events = [dict(id=i, context_code=f'course_{i}', title='Lab', start_at='2026-12-14T09:00:00Z')
                       for i in (1, 2)]
        self.store.ingest('account', 'calendar_events', self.events, OLD)

    def test_failed_course_neither_replaced_nor_retired_until_retry(self):
        self.store.db.execute("""CREATE TRIGGER reject_course BEFORE INSERT ON observations
            WHEN NEW.scope='course_2' AND NEW.kind='announcements'
            BEGIN SELECT RAISE(ABORT,'synthetic disk failure'); END""")
        moved = dict(self.events[1], start_at='2026-12-14T11:00:00Z')
        for rows in ([], [moved]):
            self.desktop.run('live', [1, 2], SyntheticClient((1, 2), calendar=rows))
            state = self.desktop.state()
            self.assertEqual(state['status'], 'partial')
            self.assertEqual(self.store.objects('account', 'calendar_events'), self.events[1:])
            self.assertTrue(state['course_results']['2']['calendar_warning'])
        self.store.db.execute('DROP TRIGGER reject_course')
        self.desktop.run('live', [2], SyntheticClient((2,), calendar=[moved]))
        self.assertEqual(self.store.objects('account', 'calendar_events'), [moved])
        self.assertFalse(self.desktop.state()['course_results']['2']['calendar_warning'])

    def test_no_committed_course_keeps_raw_evidence_without_claiming_coverage(self):
        self.store.db.execute("""CREATE TRIGGER reject_course BEFORE INSERT ON observations
            WHEN NEW.kind='announcements' BEGIN SELECT RAISE(ABORT,'synthetic disk failure'); END""")
        moved = dict(self.events[0], title='New room')
        self.desktop.run('live', [1], SyntheticClient(calendar=[moved]))
        self.assertEqual(self.desktop.state()['status'], 'failed')
        self.assertEqual(self.store.objects('account', 'calendar_events'), self.events)
        digest, complete = self.store.db.execute("""
            SELECT o.snapshot_hash,c.complete FROM observations o JOIN observation_coverage c USING(run,scope,kind)
            WHERE kind='calendar_events' AND run!=?""", (OLD,)).fetchone()
        self.assertEqual(complete, 0)
        self.assertEqual(json.loads((self.root/'raw/account/calendar_events'/f'{digest}.json').read_text()), [moved])

    def assert_partial(self, code, retryable):
        state = self.desktop.state()
        self.assertEqual((state['status'], state['failure_code'], state['retryable']), ('partial', code, retryable))
        self.assertEqual(state['last_live_success_at'], OLD)
        self.assertEqual(state['last_success_at'], OLD)
        course = state['course_results']['1']
        self.assertEqual(course['status'], 'success')
        self.assertIn(course['calendar_warning'], state['message'])
        self.assertEqual(self.store.objects('account', 'calendar_events'), self.events)

    def test_invalid_rows_cannot_replace_or_retire_events(self):
        moved = dict(self.events[0], title='New room')
        undated = dict(id=1, context_code='course_1', title='Undated')
        for rows in ([self.events[1]], [moved, self.events[1]], [dict(moved, id='')], [dict(moved, title=' ')],
                     [dict(moved, start_at=None)], [dict(moved, end_at='2026-12-14T16:59:00+08:00')],
                     [undated], [dict(undated, id=3)], [moved, dict(moved, id=2)]):
            with self.subTest(rows=rows):
                self.desktop.run('live', [1], SyntheticClient(calendar=rows))
                self.assert_partial('calendar_read_failed', False)
                self.assertFalse(self.desktop.state()['pagination_complete'])
        self.assertEqual(self.store.db.execute(
            "SELECT count(*) FROM observations WHERE kind='calendar_events'").fetchone(), (1,))

    def test_timeout_and_save_failure_recover_independently(self):
        fail = lambda path: 'canvas_timeout' if '/calendar_events?' in path else None
        self.desktop.run('live', [1], SyntheticClient(fail=fail))
        self.assert_partial('calendar_read_failed', True)
        self.store.db.execute("""CREATE TRIGGER reject_calendar BEFORE INSERT ON observations
            WHEN NEW.kind='calendar_events' BEGIN SELECT RAISE(ABORT,'synthetic disk failure'); END""")
        self.desktop.run('live', [1], SyntheticClient())
        self.assert_partial('calendar_save_failed', True)
        self.store.db.execute('DROP TRIGGER reject_calendar')
        self.desktop.run('live', [2], SyntheticClient((2,), calendar=self.events[1:]))
        self.assertTrue(self.desktop.state()['course_results']['1']['calendar_warning'])
        self.desktop.run('live', [1], SyntheticClient())
        state = self.desktop.state()
        self.assertEqual(state['status'], 'success')
        self.assertFalse(state['course_results']['1']['calendar_warning'])
        self.assertEqual(self.store.objects('account', 'calendar_events'), self.events[1:])

    def test_grading_failure_keeps_weight_until_confirmed_empty(self):
        self.store.ingest('course_1', 'assignment_groups', [dict(id=7, name='Quiz', group_weight=80)], OLD)
        fail = lambda path: 'canvas_timeout' if '/assignment_groups?' in path else None
        index = self.root/'assistant_shared/STUDY_INDEX.json'
        self.desktop.run('live', [1], SyntheticClient(fail=fail))
        state = self.desktop.state()
        self.assertEqual((state['status'], state['failure_code']), ('partial', 'grading_read_failed'))
        self.assertTrue(state['retryable'])
        self.assertIn(state['course_results']['1']['grading_warning'], state['message'])
        self.assertEqual(json.loads(index.read_text())['courses'][0]['assignment_groups'][0]['weight'], 80)
        self.desktop.run('live', [1], SyntheticClient())
        self.assertEqual(self.desktop.state()['status'], 'success')
        self.assertEqual(json.loads(index.read_text())['courses'][0]['assignment_groups'], [])

    def test_selected_task_states(self):
        store = self.desktop.wb.store
        store.save_state('one', {'note': 'A'})
        store.save_state('two', {'note': 'B'})
        self.assertEqual(store.task_states(['one']), {'one': {'note': 'A'}})
        self.assertEqual(store.task_states([]), {})
        self.assertEqual(set(store.task_states()), {'one', 'two'})
