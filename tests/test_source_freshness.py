import datetime as dt
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(ROOT))

from sync import Store as SyncStore
import study_portal
import study_reader
from change_feed import feed, notify_changes
from workbench_store import Store as WorkbenchStore
from native_reminders import Bridge
from reminder_export_test_support import authorize_fake_bridge


def fixture(root, generation_status='success', assignment_observed=True,
            submission_observed=True):
    """Create a fully synthetic Canvas snapshot; no account/network access."""
    root = Path(root)
    current = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    run_id = current.isoformat()
    old = (current - dt.timedelta(minutes=2)).isoformat()
    assignment = {
        'id': 2, 'name': 'Synthetic essay',
        'description': 'Synthetic assignment body.',
        'due_at': (current + dt.timedelta(days=4)).isoformat(),
        'all_dates': [{'user_id': 901, 'due_at': '2035-05-16T00:00:00Z'}],
        'overrides': [{'id': 71, 'student_ids': [901], 'due_at': '2035-05-18T00:00:00Z'}],
        'points_possible': 10,
        'submission': {'workflow_state': 'submitted', 'submitted_at': old},
        'html_url': 'https://canvas.example/courses/42/assignments/2',
    }
    submission = {'id': 92, 'assignment_id': 2, 'workflow_state': 'submitted',
                  'submitted_at': old}
    course = {'id': 42, 'course_code': 'DEMO1001', 'name': 'Synthetic Biology',
              'term': {'name': 'Synthetic Term'}, 'workflow_state': 'available',
              'enrollments': [{'enrollment_state': 'active'}]}
    store = SyncStore(root)
    store.ingest('account', 'known_courses', [course], run_id)
    if assignment_observed:
        store.ingest('course_42', 'assignments', [assignment], run_id)
    else:
        store.ingest('course_42', 'assignments', [assignment], old)
        store.ingest('course_42', 'assignments', [], run_id)
    store.endpoint('course_42', 'assignments', 'ok', run_id)
    if submission_observed:
        store.ingest('course_42', 'submission_2', [submission], run_id)
    else:
        store.ingest('course_42', 'submission_2', [submission], old)
        store.ingest('course_42', 'submission_2', [], run_id)
    store.endpoint('course_42', 'submission_2', 'ok', run_id)
    store.db.commit()
    store.db.close()
    (root/'SOURCE_GENERATION.json').write_text(json.dumps({
        'id': run_id, 'status': generation_status, 'at': run_id,
        'started_at': run_id, 'valid_run_ids': [run_id],
    }))
    (root/'RUN_RESULT.json').write_text(json.dumps({
        'at': run_id, 'started_at': run_id,
        'source_generation_id': run_id, 'status': generation_status,
    }))
    return run_id


class SourceGenerationSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_success_generation_confirms_only_objects_seen_in_its_response(self):
        fixture(self.root, assignment_observed=False)
        data = study_portal.build(self.root)
        item = next(x for x in data['items'] if x['kind'] == 'assignments')
        self.assertEqual(item['source_confirmation']['status'], 'unconfirmed')
        self.assertEqual(item['source_confirmation']['reason'],
                         'object_not_observed_in_latest_successful_response')

    def test_partial_failure_keeps_endpoint_evidence_but_blocks_current_claims_and_reminders(self):
        fixture(self.root, generation_status='partial_failure')
        data = study_portal.build(self.root)
        item = next(x for x in data['items'] if x['kind'] == 'assignments')
        self.assertEqual(item['source_confirmation']['status'], 'confirmed_with_generation_limits')
        self.assertTrue(item['source_confirmation']['confirmed_in_generation'])
        self.assertFalse(item['source_confirmation']['actionable'])
        self.assertEqual(item['submission_confirmation']['status'], 'confirmed_with_generation_limits')
        self.assertIn('上次同步记录：submitted（本轮未确认）', item['submission_label'])
        self.assertEqual(item['actionability_status'], 'source_needs_review')
        task = WorkbenchStore(self.root).tasks()[0]
        self.assertFalse(task['native_enabled'])
        self.assertEqual(task['canvas_submission_status'], 'last_known_unconfirmed')

    def test_partial_failure_clears_alarms_already_scheduled_for_course_default(self):
        fixture(self.root, generation_status='partial_failure')
        data = study_portal.build(self.root)
        task = WorkbenchStore(self.root)
        row = task.tasks()[0]
        task.edit_task(row['key'], {'native_enabled': True})  # Retained user toggle.
        row = task.tasks()[0]
        bridge = Bridge(task, 'unused')
        bridge.rows = [{'key': row['key'], 'id': 'native-1', 'completed': False,
                        'due_epoch': row['due_epoch'], 'alarms': [row['due_epoch'] - 3600]}]
        applied = []
        def call(mode, payload=None, **kwargs):
            if mode == 'list':
                return {'status': 'ready', 'calendar_id': 'managed', 'account': 'iCloud',
                        'reminders': list(bridge.rows)}
            if mode == 'apply':
                applied.extend(payload['tasks'])
                for desired in payload['tasks']:
                    if desired.get('alarms_only'):
                        bridge.rows[0]['alarms']=[];continue
                    bridge.rows=[dict(key=desired['key'],id='native-1',completed=desired['completed'],
                                      due_epoch=desired['due_epoch'],alarms=desired['alarm_epochs'],
                                      title=desired['title'],notes=desired['notes'])]
                return {'status':'ready','calendar_id':'managed','account':'iCloud',
                        'reminders':list(bridge.rows)}
            raise AssertionError(mode)
        bridge.call=call
        authorize_fake_bridge(bridge)
        bridge.sync()
        self.assertEqual(task.tasks()[0]['native_enabled'], True)
        self.assertTrue(applied)
        self.assertEqual(applied[0]['alarm_epochs'], [])
        self.assertTrue(applied[0]['alarms_only'])
        self.assertNotIn('due_epoch',applied[0]);self.assertNotIn('completed',applied[0])

    def test_partial_failure_notification_marks_submission_unconfirmed_and_preserves_due_history(self):
        run_id = fixture(self.root, generation_status='partial_failure')
        study_portal.build(self.root)
        before = {'due_at': '2035-05-15T00:00:00Z'}
        after = {'due_at': '2035-05-16T00:00:00Z', 'points_possible': 10}
        sub_before = {'assignment_id': 2, 'workflow_state': 'unsubmitted'}
        sub_after = {'assignment_id': 2, 'workflow_state': 'submitted'}
        with sqlite3.connect(self.root/'history.sqlite3') as db:
            db.execute('INSERT INTO changes VALUES(?,?,?,?,?,?,?)',
                       (run_id, 'course_42', 'assignments', '2', 'updated',
                        json.dumps(before), json.dumps(after)))
            db.execute('INSERT INTO changes VALUES(?,?,?,?,?,?,?)',
                       (run_id, 'course_42', 'submission_2', '92', 'updated',
                        json.dumps(sub_before), json.dumps(sub_after)))
        events = feed(self.root, runs=[run_id])
        source_events = [event for item in events for event in item.get('events', [item])]
        due_event = next(event for event in source_events
                         if 'due_at' in event['changed_fields']
                         and event['after'].get('due_at') == after['due_at'])
        self.assertEqual(due_event['before']['due_at'], before['due_at'])
        self.assertEqual(due_event['after']['due_at'], after['due_at'])
        self.assertFalse(due_event['due_actionable'])
        self.assertEqual(due_event['source_confirmation']['status'],
                         'confirmed_with_generation_limits')
        with patch('change_feed.enqueue', return_value=True) as enqueue:
            self.assertTrue(notify_changes(self.root, [run_id]))
        message = enqueue.call_args.args[2]
        self.assertIn('课程默认日期的个人适用性尚未核实', message)
        self.assertIn('本轮未确认', message)
        self.assertNotIn('submitted', message)

    def test_reader_labels_old_submission_and_keeps_sensitive_override_locally_only(self):
        fixture(self.root, generation_status='partial_failure')
        study_reader.build(self.root)
        local = (self.root/'阅读中心/03作业与截止日期.txt').read_text()
        cloud = (self.root/'assistant_shared/items/course_42_assignments_2.md').read_text()
        self.assertIn('本轮未确认来源', local)
        self.assertIn('上次同步记录：submitted（本轮未确认）', local)
        self.assertIn('user_id', local)
        self.assertIn('student_ids', local)
        self.assertIn('overrides：存在', cloud)
        self.assertIn('all_dates：存在', cloud)
        self.assertNotIn('901', cloud)
        self.assertNotIn('student_ids', cloud)


if __name__ == '__main__':
    unittest.main(verbosity=2)
