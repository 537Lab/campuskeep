"""Offline RC5.5 scheduler, immutable source history and reminder lifecycle."""
from contextlib import contextmanager
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from daily_automation import Scheduler, ReminderLifecycle, RecordingNotificationAdapter, project_changes, instant
from workbench_store import Store as PersonalStore
from sync import Store as SourceStore


class Clock:
    def __init__(self, at=1_800_000_000): self.at = at
    def __call__(self): return self.at
    def advance(self, value): self.at += value


class Service:
    def __init__(self): self.value = {'status': 'idle', 'course_scope': [1, 2]}; self.calls = []
    def state(self): return self.value
    def save(self, value): self.value = value
    def start(self, body): self.calls.append(body); return {'ok': True}


class Automation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.wb = type('WB', (), {})()
        self.wb.root = self.root; self.wb.lock = threading.RLock(); self.wb.store = PersonalStore(self.root)
        self.clock = Clock(); self.desktop = Service(); self.files = Service(); self.download = Service()
        self.scheduler = self.new_scheduler()

    def new_scheduler(self, session='one'):
        return Scheduler(self.wb, self.desktop, self.files, self.download, self.clock, session)

    def enable(self, mode='periodic'):
        return self.scheduler.configure(dict(mode=mode, courses=[1, 2], interval=30, consent=True))

    def test_manual_requires_consent_scope_and_has_no_external_action(self):
        self.assertEqual(self.scheduler.tick(True)['status'], 'disabled')
        with self.assertRaisesRegex(ValueError, 'automatic_consent_required'):
            self.scheduler.configure(dict(mode='periodic', courses=[1], interval=30))
        with self.assertRaisesRegex(ValueError, 'sync_scope_invalid'):
            self.scheduler.configure(dict(mode='launch', courses=[3], interval=30, consent=True))
        self.assertEqual(self.desktop.calls, [])

    def test_two_rounds_restart_dedup_and_wake_catchup_once(self):
        self.enable(); self.assertEqual(self.scheduler.tick(True)['status'], 'running')
        restarted = self.new_scheduler('two')
        self.assertEqual(restarted.tick(True)['status'], 'cooldown')
        self.clock.advance(8 * 3600)
        self.assertEqual(restarted.tick()['status'], 'running')
        for _ in range(5): self.assertEqual(restarted.tick()['status'], 'cooldown')
        self.assertEqual(len(self.desktop.calls), 2)
        p = restarted.preferences()
        self.assertEqual(len(p['attempts']), 2)
        self.assertTrue(all(x['status'] == 'dispatched' for x in p['attempts']))
        self.assertEqual(p['next_due_at'], self.clock() + 1800)
        self.assertEqual(self.desktop.calls[0]['courses'], [1, 2])

    def test_app_service_loop_runs_without_any_window_and_stops_with_app(self):
        from daily_driver import DailyDriver
        driver=DailyDriver(self.wb,self.desktop,self.files,self.download)
        driver.scheduler=self.scheduler;self.enable();waits=[]
        def wait(seconds):
            waits.append(seconds);self.clock.advance(1800)
            if len(waits)==2:self.wb.closed=True
        driver.run(wait=wait)
        self.assertEqual(len(self.desktop.calls),2)
        self.assertEqual(waits,[30,30])

    def test_app_loop_manual_mode_never_dispatches(self):
        from daily_driver import DailyDriver
        driver=DailyDriver(self.wb,self.desktop,self.files,self.download)
        driver.scheduler=self.scheduler
        driver.run(wait=lambda _:setattr(self.wb,'closed',True))
        self.assertEqual(self.desktop.calls,[])

    def test_launch_loop_retries_deferred_check_and_claims_only_once(self):
        from daily_driver import DailyDriver
        for initial in ('busy','connection_required','cooldown'):
            with self.subTest(initial=initial):
                self.wb.closed=False
                self.desktop.calls=[]
                self.desktop.value={'status':'idle','course_scope':[1,2]}
                self.desktop.configured=True
                self.files.value['status']='idle'
                self.scheduler=self.new_scheduler(initial)
                self.wb.store.set_setting(self.scheduler.setting_key,{})
                driver=DailyDriver(self.wb,self.desktop,self.files,self.download)
                driver.scheduler=self.scheduler
                self.enable('launch')
                if initial=='busy':self.files.value['status']='running'
                if initial=='connection_required':self.desktop.configured=False
                if initial=='cooldown':self.desktop.value['started_at']=self.clock()-60
                waits=[]
                def wait(seconds):
                    waits.append(seconds)
                    self.files.value['status']='idle';self.desktop.configured=True
                    self.clock.advance(3600)
                    if len(waits)>=3:self.wb.closed=True
                driver.run(wait=wait)
                self.assertEqual(len(self.desktop.calls),1)
                self.assertEqual(len(driver.preferences()['attempts']),1)

    def test_launch_once_per_session_including_recreated_object(self):
        self.enable('launch'); self.scheduler.tick(True)
        self.clock.advance(7200)
        self.assertEqual(self.new_scheduler().tick(True)['status'], 'idle')
        self.assertEqual(self.new_scheduler('two').tick(False)['status'], 'idle')
        self.assertEqual(self.new_scheduler('two').tick(True)['status'], 'running')
        self.assertEqual(len(self.desktop.calls), 2)

    def test_busy_all_services_defer_without_consuming_launch(self):
        self.enable('launch')
        for service in (self.desktop, self.files, self.download):
            service.value['status'] = 'running'
            self.assertEqual(self.scheduler.tick(True)['status'], 'busy')
            service.value['status'] = 'idle'
        self.assertEqual(self.desktop.calls, [])
        self.assertEqual(self.scheduler.tick(True)['status'], 'running')

    def test_disable_cancels_future_checks_and_keeps_attempt_history(self):
        self.enable(); self.scheduler.tick(True)
        self.scheduler.configure(dict(mode='manual', interval=30))
        self.clock.advance(86400)
        self.assertEqual(self.new_scheduler('restart').tick(True)['status'], 'disabled')
        self.assertEqual(len(self.desktop.calls), 1)
        self.assertIsNone(self.scheduler.preferences()['next_due_at'])
        self.assertEqual(len(self.scheduler.preferences()['attempts']), 1)

    def test_terminal_failure_pause_survives_restart_and_explicit_resume(self):
        self.enable(); self.desktop.value['automatic_stop'] = 'test terminal stop'
        self.assertEqual(self.scheduler.tick(True)['status'], 'paused')
        self.assertEqual(self.new_scheduler('two').tick(True)['status'], 'paused')
        self.enable(); self.assertEqual(self.scheduler.tick(True)['status'], 'running')
        self.assertIsNone(self.desktop.value['automatic_stop'])

    def test_dispatch_claim_precedes_callback_and_failure_does_not_retry(self):
        self.enable()
        def fail(body):
            saved = self.wb.store.setting('rc5_auto_sync')
            self.assertEqual(saved['attempts'][-1]['status'], 'claimed')
            raise RuntimeError('private details must not be persisted')
        self.desktop.start = fail
        self.assertEqual(self.scheduler.tick(True)['status'], 'paused')
        self.clock.advance(100000)
        self.assertEqual(self.new_scheduler('two').tick(True)['status'], 'paused')
        self.assertNotIn('private details', json.dumps(self.scheduler.preferences()))

    def test_zero_and_backward_clocks_do_not_duplicate_attempts(self):
        self.clock.at = 0; self.enable(); self.scheduler.tick(True)
        self.assertEqual(self.scheduler.tick()['status'], 'cooldown')
        self.clock.at = -100
        self.assertEqual(self.new_scheduler('restart').tick(True)['status'], 'cooldown')
        self.assertEqual(len(self.desktop.calls), 1)

    def test_channel_registration_ignores_inherited_consent_and_checks_metadata_only(self):
        self.wb.store.set_setting('rc5_auto_sync', dict(mode='periodic', courses=[1], interval=30, consent=True))
        self.desktop.config = dict(app_channel='beta', canvas_url='https://canvas.example.invalid', automatic_sync_enabled=False)
        self.desktop.configured = True
        beta = self.new_scheduler('beta-session')
        self.assertEqual(beta.preferences()['mode'], 'manual')
        self.assertEqual(beta.tick(True)['status'], 'disabled')
        self.wb.store.set_setting('rc55_auto_sync:beta', dict(mode='periodic', courses=[1], interval=30))
        self.assertEqual(beta.tick(True)['status'], 'disabled')
        beta.configure(dict(mode='periodic', courses=[1], interval=30, consent=True))
        with patch('keychain_setup.read', side_effect=AssertionError('secret read forbidden')):
            self.assertEqual(beta.tick(True)['status'], 'connection_required')
            self.wb.store.set_setting('channel_canvas_connection', dict(status='saved', origin=self.desktop.config['canvas_url'], service='legacy.canvas-token'))
            self.assertEqual(beta.tick(True)['status'], 'connection_required')
            self.wb.store.set_setting('channel_canvas_connection', dict(status='saved', origin=self.desktop.config['canvas_url'], service='io.github.537lab.campuskeep.beta.canvas-token'))
            self.assertEqual(beta.tick(True)['status'], 'running')
        self.assertEqual(len(self.desktop.calls), 1)
        self.assertEqual(self.wb.store.setting('rc5_auto_sync')['courses'], [1])
        self.assertTrue(beta.preferences()['explicit_consent'])
        self.desktop.config['app_channel'] = 'stable'
        self.assertEqual(self.new_scheduler('stable-session').preferences()['mode'], 'manual')

    def test_connection_unavailable_does_not_consume_attempt(self):
        self.enable(); self.desktop.configured = False
        self.assertEqual(self.scheduler.tick(True)['status'], 'connection_required')
        self.assertEqual(self.scheduler.preferences()['attempts'], [])
        self.desktop.configured = True
        self.assertEqual(self.scheduler.tick(True)['status'], 'running')

    def test_concurrent_scheduler_instances_share_one_persisted_claim(self):
        from concurrent.futures import ThreadPoolExecutor
        self.enable()
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda n: self.new_scheduler(str(n)).tick(True), range(8)))
        self.assertEqual(sum(r['status'] == 'running' for r in results), 1)
        self.assertEqual(len(self.desktop.calls), 1)

    def source(self):
        store = SourceStore(self.root); self.addCleanup(store.db.close); return store

    def ingest(self, source, kind, rows, n, complete=True):
        source.ingest('course_1', kind, rows, f'round-{n}', complete=complete,
                      observed_at=f'2026-10-{20 + n:02d}T00:00:00Z')

    def test_complete_baseline_then_two_sync_rounds_have_all_semantic_changes(self):
        from desktop_sync import DesktopSync
        desktop = DesktopSync.__new__(DesktopSync); desktop.wb = self.wb
        desktop.config = {'canvas_url': 'https://canvas.example.invalid'}
        a = {'id': 1, 'name': 'Work', 'description': 'First', 'due_at': '2026-11-10T00:00:00Z',
             'submission': {'workflow_state': 'unsubmitted'}}
        n = {'id': 2, 'title': 'Notice', 'message': 'First', 'posted_at':'2026-10-20T12:00:00Z'}
        batch = {'course': {'id': 1, 'name': 'Synthetic', 'course_code': 'TEST'}, 'assignments': [a], 'announcements': [n]}
        with patch('desktop_sync.now', return_value='2026-10-20T00:00:00Z'):
            desktop.apply_batches([batch], 'baseline', 'mock', complete=True)
        self.assertEqual(project_changes(self.root, set()), [])
        batch['assignments'] = [dict(a, description='Updated', due_at='2026-11-11T00:00:00Z', submission={'workflow_state': 'submitted'}), dict(a, id=3)]
        batch['announcements'] = [dict(n, message='Updated'), dict(n, id=4)]
        with patch('desktop_sync.now', return_value='2026-10-21T00:00:00Z'):
            desktop.apply_batches([batch], 'second', 'mock', complete=True)
        rows = project_changes(self.root, set()); self.assertEqual(len(rows), 4)
        labels = {label for row in rows for label in row['labels']}
        self.assertTrue({'新作业', '作业要求修改', '截止日期变化', '提交状态变化', '新公告', '公告正文修改'} <= labels)
        ids = {r['id'] for r in rows}
        with patch('desktop_sync.now', return_value='2026-10-22T00:00:00Z'):
            desktop.apply_batches([batch], 'unchanged', 'mock', complete=True)
        self.assertEqual({r['id'] for r in project_changes(self.root, ids)}, ids)
        self.assertTrue(all(r['read'] for r in project_changes(self.root, ids)))

    def test_recurring_versions_have_distinct_ids_and_restart_read_state(self):
        source = self.source()
        for n, body in enumerate(('A', 'B', 'A', 'B')):
            self.ingest(source, 'assignments', [{'id': 1, 'description': body}], n)
        rows = project_changes(self.root, set())
        self.assertEqual(len(rows), 3); self.assertEqual(len({r['id'] for r in rows}), 3)
        self.wb.store.set_setting('rc5_seen_changes', [r['id'] for r in rows])
        reopened = PersonalStore(self.root)
        self.assertTrue(all(r['read'] for r in project_changes(self.root, set(reopened.setting('rc5_seen_changes')))))

    def test_availability_and_submission_changes_count_once_without_url_noise(self):
        from desktop_sync import DesktopSync
        desktop=DesktopSync.__new__(DesktopSync);desktop.wb=self.wb
        desktop.config={'canvas_url':'https://canvas.example.invalid'}
        task={'id':1,'name':'Work','locked_for_user':False,'availability_status':'available',
              'submission':{'workflow_state':'unsubmitted','preview_url':'old'}}
        batch={'course':{'id':1,'name':'Test'},'assignments':[task],'announcements':[]}
        with patch('desktop_sync.now',return_value='2026-10-20T00:00:00Z'):
            desktop.apply_batches([batch],'base','mock',complete=True)
        batch['assignments']=[dict(task,locked_for_user=True,availability_status='locked',
                                  submission={'workflow_state':'submitted','preview_url':'new'})]
        with patch('desktop_sync.now',return_value='2026-10-21T00:00:00Z'):
            result=desktop.apply_batches([batch],'next','mock',complete=True)
        self.assertEqual(result[1]['change_count'],1)
        event=project_changes(self.root,set())[0]
        self.assertTrue({'提交入口状态变化','提交状态变化'}<=set(event['labels']))
        batch['assignments'][0]['submission']['preview_url']='rotated'
        with patch('desktop_sync.now',return_value='2026-10-22T00:00:00Z'):
            result=desktop.apply_batches([batch],'url-only','mock',complete=True)
        self.assertEqual(result[1]['change_count'],0)
        self.assertEqual(len(project_changes(self.root,set())),1)

    def test_changed_snapshot_bytes_cannot_manufacture_a_change(self):
        source=self.source()
        self.ingest(source,'assignments',[{'id':1,'description':'A'}],0)
        self.ingest(source,'assignments',[{'id':1,'description':'B'}],1)
        event=project_changes(self.root,set())[0]
        raw=self.root/'raw/course_1/assignments'/(event['source_version']+'.json')
        raw.write_text('[{"id":1,"description":"forged"}]')
        self.assertEqual(project_changes(self.root,set()),[])

    def test_separate_submission_change_opens_its_assignment(self):
        source=self.source()
        self.ingest(source,'submissions',[{'id':9,'assignment_id':7,'workflow_state':'unsubmitted'}],0)
        self.ingest(source,'submissions',[{'id':9,'assignment_id':7,'workflow_state':'submitted'}],1)
        event=project_changes(self.root,set())[0]
        self.assertEqual((event['kind'],event['key']),('assignments','course_1/assignments/7'))
        self.assertEqual(event['source_kind'],'submissions')

    def test_legacy_read_signature_never_hides_recurring_new_version(self):
        from change_feed import project
        source = self.source()
        for n, body in enumerate(('A', 'B', 'A', 'B')):
            self.ingest(source, 'assignments', [{'id': 1, 'description': body}], n)
        legacy = project('course_1', 'assignments', '1', 'updated', {'id': 1, 'description': 'A'}, {'id': 1, 'description': 'B'})['id']
        rows = project_changes(self.root, {legacy})
        self.assertEqual(sum(row['read'] for row in rows), 1)
        self.assertFalse(rows[0]['read'])

    def test_partial_observation_never_supplies_comparable_before_or_new_baseline(self):
        source = self.source()
        self.ingest(source, 'assignments', [{'id': 1, 'description': 'Partial'}], 0, False)
        self.ingest(source, 'assignments', [{'id': 1, 'description': 'Baseline'}], 1)
        self.assertEqual(project_changes(self.root, set()), [])
        self.ingest(source, 'assignments', [{'id': 1, 'description': 'Bad partial'}], 2, False)
        self.ingest(source, 'assignments', [{'id': 1, 'description': 'Baseline'}], 3)
        self.assertEqual(project_changes(self.root, set()), [])

    def test_empty_baseline_and_missing_then_reappeared_is_not_new(self):
        source = self.source()
        self.ingest(source, 'announcements', [], 0)
        self.ingest(source, 'announcements', [{'id': 1, 'title': 'One', 'message': 'Text'}], 1)
        self.ingest(source, 'announcements', [], 2)
        self.ingest(source, 'announcements', [{'id': 1, 'title': 'One', 'message': 'Text'}], 3)
        rows = project_changes(self.root, set())
        self.assertEqual(len(rows), 1); self.assertEqual(rows[0]['labels'], ['首次发现公告'])

    def test_first_observation_distinguishes_old_unknown_and_new_publication(self):
        source=self.source();self.ingest(source,'announcements',[],0)
        self.ingest(source,'announcements',[
            {'id':1,'title':'Old','posted_at':'2026-10-01T00:00:00Z'},
            {'id':2,'title':'Unknown'},
            {'id':3,'title':'New','posted_at':'2026-10-20T12:00:00Z'},
            {'id':4,'title':'Created only','created_at':'2026-10-20T12:00:00Z'}],1)
        rows={r['key'].split('/')[-1]:r for r in project_changes(self.root,set())}
        self.assertEqual(rows['1']['labels'],['首次发现公告'])
        self.assertEqual(rows['2']['labels'],['首次发现公告'])
        self.assertEqual(rows['3']['labels'],['新公告'])
        self.assertEqual(rows['4']['labels'],['首次发现公告'])
        self.assertTrue(all(r['event']=='new' for r in rows.values()))

    def test_new_announcement_projection_never_claims_content_modification(self):
        from product_experience import project
        notice={'key':'course_1/announcements/1','kind':'announcements','title':'Notice',
                'text':'Read this.','source_published_at':'2026-10-20T12:00:00Z'}
        change={'id':'new','key':notice['key'],'kind':'announcements','event':'new',
                'labels':['新公告'],'at':'2026-10-21T00:00:00Z','read':False}
        view={'announcements':[notice],'recent_changes':[change],'tasks':[]}
        project(self.wb,view);self.assertIsNone(view['activities'][0].get('changed_at'))
        change.update(event='updated',labels=['公告正文修改']);project(self.wb,view)
        self.assertEqual(view['activities'][0]['changed_at'],change['at'])

    def test_submission_profile_changes_are_not_submission_fact_changes(self):
        source = self.source()
        a = {'id': 1, 'description': 'Same', 'submission': {'workflow_state': 'submitted', 'preview_url': 'one'}}
        self.ingest(source, 'assignments', [a], 0)
        self.ingest(source, 'assignments', [dict(a, submission={'workflow_state': 'submitted', 'preview_url': 'two'})], 1)
        self.assertEqual(project_changes(self.root, set()), [])

    def test_submitted_canvas_task_reminds_while_personal_work_remains(self):
        task = dict(key='course_1/assignments/1', kind='canvas', status='todo',
                    personal_due=self.clock() + 10, canvas_status={'resolved': True}, personal_work_remaining=True)
        lifecycle = ReminderLifecycle(self.wb.store, self.clock)
        lifecycle.reconcile([task], {task['key']: {'reminder_offset': '1'}})
        self.assertTrue(task['reminder_due'])
        task['status'] = 'waiting'
        lifecycle.reconcile([task], {task['key']: {'reminder_offset': '1'}})
        self.assertIsNone(task['reminder_at'])

    def test_submission_only_change_has_useful_metadata_and_stable_identity(self):
        source = self.source()
        a = {'id': 1, 'name': 'Synthetic work', 'submission': {'workflow_state': 'unsubmitted'}}
        self.ingest(source, 'assignments', [a], 0)
        self.ingest(source, 'assignments', [dict(a, submission={'workflow_state': 'submitted'})], 1)
        rows = project_changes(self.root, set())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['title'], 'Synthetic work')
        self.assertEqual(rows[0]['labels'], ['提交状态变化'])
        self.assertEqual(project_changes(self.root, set())[0]['id'], rows[0]['id'])

    def test_explicit_incomplete_coverage_overrides_legacy_transport_marker(self):
        source = self.source()
        self.ingest(source, 'announcements', [], 0)
        self.ingest(source, 'announcements', [{'id': 1, 'title': 'Unconfirmed'}], 1, False)
        source.db.execute('create table rc2_source_evidence(run text,scope text)')
        source.db.execute('insert into rc2_source_evidence values(?,?)', ('round-1', 'course_1'))
        source.db.commit()
        self.assertEqual(project_changes(self.root, set()), [])

    def manual(self, due=None):
        due = self.clock() + 86400 * 3 if due is None else due
        key = self.wb.store.add_task({'title': 'Synthetic personal task', 'due_at': due})
        self.wb.store.edit_task(key, {'reminder_offset': '1'})
        return key

    def reconcile(self, lifecycle):
        tasks = self.wb.store.tasks(); result = lifecycle.reconcile(tasks); return tasks, result

    def test_due_in_app_dedup_persists_across_restart_and_channels(self):
        self.manual(self.clock() + 10)
        self.clock.advance(20)
        tasks, first = self.reconcile(ReminderLifecycle(self.wb.store, self.clock))
        self.assertEqual(len(first['newly_due']), 1); self.assertTrue(tasks[0]['reminder_due'])
        tasks, restarted = self.reconcile(ReminderLifecycle(PersonalStore(self.root), self.clock))
        self.assertEqual(restarted['newly_due'], []); self.assertFalse(tasks[0]['reminder_new'])
        self.assertTrue(tasks[0]['reminder_due'])
        _, separate = self.reconcile(ReminderLifecycle(self.wb.store, self.clock, channel='test'))
        self.assertEqual(len(separate['newly_due']), 1)

    def test_mock_plans_reschedule_cancel_on_status_off_and_expiry(self):
        key = self.manual(); adapter = RecordingNotificationAdapter()
        lifecycle = ReminderLifecycle(self.wb.store, self.clock, adapter)
        self.reconcile(lifecycle); self.reconcile(lifecycle)
        self.assertEqual(len(adapter.plans), 1)
        self.wb.store.edit_task(key, {'personal_due': self.clock() + 86400 * 5})
        self.reconcile(lifecycle)
        self.assertEqual(len(adapter.plans), 2); self.assertEqual(len(adapter.cancellations), 1)
        self.clock.advance(86400 * 4)
        tasks, expired = self.reconcile(lifecycle)
        self.assertEqual(len(expired['cancellations']), 1); self.assertTrue(tasks[0]['reminder_due'])
        for status in ('done', 'archived', 'waiting'):
            self.wb.store.edit_task(key, {'status': 'todo', 'personal_due': self.clock() + 86400 * 3})
            self.reconcile(lifecycle)
            self.wb.store.edit_task(key, {'status': status})
            tasks, cancelled = self.reconcile(lifecycle)
            self.assertIsNone(tasks[0]['reminder_at']); self.assertEqual(len(cancelled['cancellations']), 1)
        self.wb.store.edit_task(key, {'status': 'todo', 'reminder_offset': '1'})
        self.reconcile(lifecycle)
        self.wb.store.edit_task(key, {'reminder_offset': 'off'})
        tasks, cancelled = self.reconcile(lifecycle)
        self.assertEqual(tasks[0]['reminder_delivery'], 'off'); self.assertEqual(len(cancelled['cancellations']), 1)

    def test_submitted_source_date_cancels_but_explicit_goal_and_custom_survive(self):
        task = dict(key='course_1/assignments/1', kind='canvas', status='todo',
                    due_epoch=self.clock() + 864000, deadline_authoritative=True,
                    deadline_actionable=True, source_current=True,
                    canvas_status={'state':'unsubmitted','resolved': False}, personal_work_remaining=True)
        adapter = RecordingNotificationAdapter()
        lifecycle = ReminderLifecycle(self.wb.store, self.clock, adapter)
        state = {task['key']: {'reminder_offset': '1'}}
        lifecycle.reconcile([task], state)
        self.assertEqual(len(adapter.plans), 1)
        task['canvas_status']['resolved'] = True
        result = lifecycle.reconcile([task], state)
        self.assertIsNone(task['reminder_at']); self.assertEqual(len(result['cancellations']), 1)
        task['personal_due'] = self.clock() + 864000
        lifecycle.reconcile([task], state)
        self.assertIsNotNone(task['reminder_at'])
        task.pop('personal_due'); task.pop('due_epoch')
        state[task['key']] = {'reminder_offset': 'custom', 'reminder_custom': self.clock() + 1000}
        lifecycle.reconcile([task], state)
        self.assertEqual(task['reminder_at'], self.clock() + 1000)
        task['status'] = 'waiting'
        lifecycle.reconcile([task], state)
        self.assertIsNone(task['reminder_at'])

    def test_unchanged_projection_performs_no_settings_write(self):
        self.manual(); lifecycle = ReminderLifecycle(self.wb.store, self.clock)
        self.reconcile(lifecycle)
        before = self.wb.store.setting('rc55_reminders:beta')
        self.clock.advance(10)
        statements = []
        original = self.wb.store.db
        @contextmanager
        def observed_db():
            with original() as connection:
                connection.set_trace_callback(statements.append)
                yield connection
        with patch.object(self.wb.store, 'db', observed_db):
            self.reconcile(lifecycle)
        after = self.wb.store.setting('rc55_reminders:beta')
        self.assertEqual(before, after)
        self.assertFalse(any(q.lower().startswith(('insert', 'update', 'delete')) for q in statements))

    def test_beta_cannot_inherit_notification_authorization_or_call_native_adapter(self):
        self.manual(); self.wb.store.set_setting('notifications', {'authorized': True, 'enabled': True})
        lifecycle = ReminderLifecycle(self.wb.store, self.clock)
        tasks, result = self.reconcile(lifecycle)
        self.assertEqual(result['system_notifications'], 'disabled_for_channel')
        self.assertEqual(result['plans'], [])
        self.assertEqual(tasks[0]['system_notification_status'], 'disabled_for_channel')
        with self.assertRaisesRegex(ValueError, 'offline_notification_adapter_required'):
            ReminderLifecycle(self.wb.store, self.clock, object())

    def test_absolute_timezone_custom_reminder_and_unknown_canvas_date(self):
        self.assertEqual(instant('2026-11-01T01:30:00-04:00') + 3600, instant('2026-11-01T01:30:00-05:00'))
        self.assertIsNone(instant('2026-11-01T01:30:00'))
        self.assertIsNone(instant(float('nan')))
        task = dict(key='course_1/assignments/1', kind='canvas', status='todo', due_epoch=self.clock() + 864000)
        lifecycle = ReminderLifecycle(self.wb.store, self.clock)
        lifecycle.reconcile([task], {task['key']: {'reminder_offset': '1'}})
        self.assertIsNone(task['reminder_at'])
        task['personal_due'] = self.clock() + 86400
        target = '2026-11-01T01:30:00-05:00'
        lifecycle.reconcile([task], {task['key']: {'reminder_offset': 'custom', 'reminder_custom': target}})
        self.assertEqual(task['reminder_at'], instant(target))


if __name__ == '__main__': unittest.main()
