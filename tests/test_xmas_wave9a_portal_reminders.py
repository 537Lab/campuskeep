"""Offline regression cases for portal evidence, brief exports and reviewed imports."""
import datetime as dt
import io
import json
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import reminder_policy
import reminder_preferences
import study_briefs
import study_portal as portal
from native_reminders import Bridge
from sync import Store as SourceStore
from workbench_store import Store


def seed(root, course='42', conflict=False):
    now = portal.now()
    at = now.isoformat()
    source = SourceStore(root)
    submission = {'workflow_state': 'unsubmitted'}
    if conflict:
        submission['submitted_at'] = at
    try:
        source.ingest('account', 'known_courses', [dict(id=int(course), course_code='Course'+course,
                      enrollments=[{'enrollment_state': 'active'}])], at)
        scope = 'course_' + course
        source.ingest(scope, 'assignments', [dict(id=2, name='Assignment '+course, points_possible=10,
                      due_at=(now + dt.timedelta(days=2)).isoformat(), submission=submission)], at)
        source.endpoint(scope, 'assignments', 'ok', at)
    finally:
        source.db.close()
    (root/'SOURCE_GENERATION.json').write_text(json.dumps(dict(id=at, valid_run_ids=[at], at=at, status='success')))
    (root/'RUN_RESULT.json').write_text(json.dumps(dict(source_generation_id=at, at=at, status='success')))
    return now


class Wave9a(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir='/private/tmp')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_parallel_build_separates_roots(self):
        roots = [self.root/'42', self.root/'43']
        for root in roots:
            seed(root, root.name)
        barrier = threading.Barrier(2, timeout=5)
        lock_file = portal.lock_file
        original = portal.ROOT

        def synchronize(lock, exclusive):
            lock_file(lock, exclusive=exclusive)
            barrier.wait()

        with patch.object(portal, 'lock_file', synchronize), ThreadPoolExecutor(2) as pool:
            indexes = list(pool.map(portal.build, roots))
        self.assertEqual(portal.ROOT, original)
        for root, index in zip(roots, indexes):
            self.assertEqual(index['items'][0]['course_id'], root.name)
            self.assertEqual(json.loads((root/'assistant_shared/STUDY_INDEX.json').read_text()), index)
            self.assertIn('Assignment '+root.name, (root/'阅读中心/07学习信息入口.md').read_text())

    def test_read_and_news_recheck_age_and_generation(self):
        now = seed(self.root)
        data = portal.build(self.root)
        item = data['items'][0]
        self.assertEqual(item['actionability_status'], 'actionable')
        self.assertIn('本轮确认', portal.effective_view(item, data, self.root)['submission_label'])
        for seconds, status in [(6*3600+1, 'stale'), (0, 'unconfirmed')]:
            if not seconds:
                (self.root/'RUN_RESULT.json').write_text('{"status":"running"}')
            with self.subTest(status=status), patch.object(portal, 'now', return_value=now+dt.timedelta(seconds=seconds)):
                query = portal.query_news(data, root=self.root)
                self.assertFalse(query['source_health'][0]['source_confirmation']['actionable'])
                self.assertEqual(query['source_health'][0]['stale'], status=='stale')
                news = query['unverified_date_records'][0]
                with patch.object(portal, 'ROOT', self.root), patch.object(sys, 'argv', ['portal', 'read', item['key']]), redirect_stdout(io.StringIO()) as stdout:
                    portal.main()
                for row in (news, json.loads(stdout.getvalue())):
                    self.assertEqual(row['submission_confirmation']['status'], status)
                    self.assertFalse(row['submission_confirmation']['actionable'])
                    self.assertFalse(row['source_confirmation']['actionable'])
                    self.assertNotEqual(row['actionability_status'], 'actionable')
                    self.assertIn('上次同步记录', row['submission_label'])
                    self.assertNotEqual(row['submission']['workflow_state'], 'unsubmitted')
                    self.assertEqual(row['submission']['last_known_workflow_state'], 'unsubmitted')
        self.assertEqual(item['submission_confirmation']['status'], 'current')
        seed(self.root)
        changed = portal.effective_view(item, data, self.root)
        self.assertEqual(changed['submission_confirmation']['status'], 'unconfirmed')
        self.assertNotEqual(changed['actionability_status'], 'actionable')

    def test_conflicting_submission_is_unknown(self):
        at = seed(self.root, conflict=True).isoformat()
        data = portal.build(self.root)
        item = data['items'][0]
        raw = {'workflow_state': 'unsubmitted', 'submitted_at': at}
        self.assertIn('未知', portal.submission_label(raw, {'status': 'current'}))
        self.assertEqual(item['submission']['workflow_state'], 'unknown')
        self.assertEqual(item['submission']['submitted_at'], at)
        # Previously generated indexes can still contain a conflicting current label.
        item.update(submission=raw, submission_label='本轮确认：unsubmitted',
                    submission_confirmation=item['source_confirmation'])
        news = portal.query_news(data, root=self.root)['unverified_date_records'][0]
        self.assertEqual(news['submission']['workflow_state'], 'unknown')
        self.assertIn('未知', news['submission_label'])
        self.assertFalse(news['submission_confirmation']['actionable'])
        self.assertNotEqual(news['actionability_status'], 'actionable')

    def test_bad_index_preserves_export_and_valid_empty_index_is_ready(self):
        seed(self.root)
        item = portal.build(self.root)['items'][0]
        Store(self.root)
        config = self.root/'config.json'
        study_briefs.atomic(config, dict(enabled=True, providers=[dict(id='offline', enabled=True, consented=True)]))
        worker = study_briefs.Worker(self.root, config)
        study_briefs.atomic(study_briefs.cache_path(self.root, item),
                            dict(status='ready', source_hash=item['content_hash'], title_zh='作业', summary_zh='原摘要',
                                 steps=[], provider='offline', model='test', mode='summary'))
        worker.export()
        index = self.root/'assistant_shared/STUDY_INDEX.json'
        outputs = [index.with_name('STUDY_BRIEFS.md'), self.root/'BRIEFS_EXPORT.json',
                   index.parent/'briefs'/(item['content_hash']+'.md')]
        saved = [p.read_bytes() for p in outputs]
        self.assertIn('原摘要', saved[0].decode())
        with patch('power_state.lid_state', return_value='open'):
            for invalid in ('{', '{}', '{"items":{}}', '{"items":[null]}', None):
                with self.subTest(invalid=invalid):
                    if invalid is None:
                        index.unlink()
                    else:
                        index.write_text(invalid)
                    with self.assertRaises((OSError, ValueError)):
                        worker.export()
                    self.assertEqual(worker.status()['status'], 'error')
                    self.assertEqual([p.read_bytes() for p in outputs], saved)
                    study_briefs.atomic(worker.status_path, {'status': 'ready'})
                    self.assertFalse(worker.run_batch())
                    self.assertEqual(worker.status()['status'], 'error')
                    self.assertIn('STUDY_INDEX', worker.status()['reason'])
            index.write_text('{"items":[]}')
            self.assertFalse(worker.run_batch())
            self.assertEqual(worker.status()['status'], 'ready')
            self.assertEqual(worker.status()['total'], 0)
            worker.export()
            self.assertEqual(json.loads(outputs[1].read_text())['total'], 0)


class ReviewedImports(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir='/private/tmp')
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.now = seed(root).timestamp()
        self.key = portal.build(root)['items'][0]['key']
        self.store = Store(root)
        self.store.save_state(self.key, dict(personal_due=self.now+86400, personal_due_override=True,
                                             status='doing', native_enabled=True, native_id='id',
                                             native_due=self.now+86400, native_completed=False))
        self.current = dict(status='ready', calendar_id='local', reminders=[
            dict(key=self.key, id='id', completed=True, due_epoch=None, alarms=[])])
        self.bridge = Bridge(self.store, 'unused')
        pref_dir = patch('ui_preferences.base_dir', return_value=root)
        pref_dir.start()
        self.addCleanup(pref_dir.stop)

    def test_skipped_course_and_items_are_never_imported(self):
        self.store.save_state('manual/task', dict(title='Personal', status='todo', native_enabled=True,
                                                   due_epoch=self.now+7200))
        self.current['reminders'].append(dict(key='manual/task', id='other', completed=True,
                                              due_epoch=self.now+7200, alarms=[]))
        before = self.store.task_states()[self.key]
        for selection in ({'types': ['manual']}, {'categories': []}, {'excluded_course_ids': ['42']}):
            reminder_preferences.save(dict(values=dict(reminder_policy.DEFAULTS, **selection),
                                           revision=reminder_preferences.snapshot()['revision']))
            plan = self.bridge.plan(self.current)
            self.assertEqual(next(i for i in plan['items'] if i['key']==self.key)['action'], 'skip')
            self.assertEqual(plan['import_keys'], ['manual/task'])
        with patch.object(self.bridge, 'call', return_value=self.current) as call:
            result = self.bridge.apply(plan['digest'], authorize_write=True)
            call.assert_called_once_with('list', {'calendar_id': 'local'})
        self.assertEqual(result['status'], 'native_observed_replan_required')
        self.assertEqual(self.store.task_states()[self.key], before)
        self.assertEqual(self.store.task_states()['manual/task']['status'], 'done')

    def test_native_read_crosses_plan_expiry(self):
        before = self.store.task_states()
        with patch('native_reminders.time.time', return_value=self.now) as clock:
            plan = self.bridge.plan(self.current)
            self.assertEqual(plan['import_keys'], [self.key])
            clock.return_value += 119

            def slow_read(mode, payload):
                self.assertEqual(mode, 'list')
                clock.return_value += 3
                return self.current

            with patch.object(self.bridge, 'call', slow_read):
                result = self.bridge.apply(plan['digest'], authorize_write=True)
        self.assertEqual(result['status'], 'plan_expired')
        self.assertEqual(self.store.task_states(), before)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE kind='native_observed'").fetchone()[0], 0)

    def test_plan_expires_during_transaction_start(self):
        before = self.store.task_states()
        with patch('native_reminders.time.time', return_value=self.now) as clock:
            plan = self.bridge.plan(self.current)
            clock.return_value += 119
            with self.store.db() as db:
                def advance_on_begin(sql):
                    if sql == 'BEGIN IMMEDIATE':
                        clock.return_value += 3
                db.set_trace_callback(advance_on_begin)
                with patch.object(self.store, 'db', return_value=db), patch.object(self.bridge, 'call', return_value=self.current):
                    result = self.bridge.apply(plan['digest'], authorize_write=True)
        self.assertEqual(result['status'], 'plan_expired')
        self.assertEqual(self.store.task_states(), before)
