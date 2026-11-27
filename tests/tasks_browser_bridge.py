"""Disposable task state for the intercepted offline browser; no real config."""
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

fixture = Path(sys.argv[1])
fixture.mkdir(parents=True, exist_ok=True)
config = fixture / 'fixture-config.json'
config.write_text(json.dumps({'canvas_url': 'https://canvas.example',
                             'data_root': str(fixture / 'data'),
                             'recordings_root': str(fixture / 'recordings'),
                             'timezone': 'Asia/Shanghai',
                             'cloud_adapter': {'type': 'disabled'}}))
os.environ['CAMPUSKEEP_CONFIG'] = str(config)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from workbench_store import Store

store = Store(fixture / 'data')
mode = sys.argv[2]
iso = lambda epoch: dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat()
if mode == 'init':
    now = int(time.time())
    (fixture / 'clock.json').write_text(json.dumps({'now': now}))
    stamp = iso(now)
    generation = {'id': stamp, 'at': stamp, 'status': 'success', 'verified': True,
                  'valid_run_ids': [stamp]}
    items = []
    for number, title, submission in [(1, 'Unverified Canvas deadline', 'unsubmitted'),
                                      (2, 'Canvas with personal goal', 'unsubmitted'),
                                      (3, 'Canvas confirmed submitted', 'submitted')]:
        proof = {'status': 'current', 'confirmed_in_generation': True,
                 'source_generation_id': stamp, 'endpoint': 'assignments',
                 'checked': stamp, 'last_success': stamp,
                 'observation_at': stamp, 'item_last_seen': stamp}
        items.append({'key': f'course_1/assignments/{number}', 'kind': 'assignments',
                      'title': title, 'course': 'DEMO1001',
                      'due_at': iso(now + 900), 'unlock_at': iso(now + 600),
                      'lock_at': iso(now + 86400), 'last_seen': stamp,
                      'source': f'https://canvas.example/courses/1/assignments/{number}',
                      'enrollments': [{'enrollment_state': 'active'}],
                      'freshness': {'status': 'ok', 'checked': stamp, 'last_success': stamp},
                      'source_confirmation': proof, 'submission_confirmation': proof,
                      'submission': {'workflow_state': submission},
                      'actionability_status': 'actionable',
                      'assessment': {'points_possible': 5}})
    shared = store.root / 'assistant_shared'
    shared.mkdir(exist_ok=True)
    (shared / 'STUDY_INDEX.json').write_text(json.dumps({
        'items': items, 'courses': [{'course': 'DEMO1001'}, {'course': 'DEMO2001'}],
        'source_generation': generation,
        'source_health': [{'scope': 'course_1', 'endpoint': 'assignments',
                          'status': 'ok', 'checked': stamp, 'last_success': stamp}]}))
    (store.root / 'SOURCE_GENERATION.json').write_text(json.dumps(generation))
    (store.root / 'RUN_RESULT.json').write_text(json.dumps({'source_generation_id': stamp,
                                                          'status': 'success', 'at': stamp}))
    for key, title, due, category, course, status in [
        ('early', 'Early routine task', now + 3600, 'routine', 'DEMO2001', 'todo'),
        ('tie-a', 'Tie A task', now + 3600, 'optional', 'DEMO2001', 'todo'),
        ('tie-z', 'Tie Z task', now + 3600, 'graded', 'DEMO1001', 'todo'),
        ('late', 'Later important task', now + 10800, 'graded', 'DEMO1001', 'doing'),
        ('undated', 'Undated personal task', None, 'routine', 'DEMO1001', 'todo'),
        ('done', 'Personally checked complete', now + 1800, 'routine', 'DEMO1001', 'done')]:
        store.save_state('manual/' + key, {'title': title, 'course': course,
                                          'due_epoch': due, 'status': status,
                                          'note': '', 'source': '', 'native_enabled': False,
                                          'policy': {'category': category, 'label': category,
                                                     'points': 10 if category == 'graded' else None,
                                                     'evidence': []}})
    store.edit_task('course_1/assignments/2', {'personal_due': now + 7200})
elif mode == 'action':
    payload = json.loads(sys.stdin.read())
    if payload.get('action') != 'task':
        raise ValueError('Only isolated personal task edits are supported')
    store.edit_task(payload['key'], payload['patch'])
elif mode == 'raw':
    print(json.dumps(store.task_states(), ensure_ascii=False))
    raise SystemExit(0)

rows = store.tasks()
now = json.loads((fixture / 'clock.json').read_text())['now']
# This row is a synthetic browser authority receipt, never a real admission.
# Backend authority is separately tested against the actual conservative gate.
template = next(row for row in rows if row['key'] == 'course_1/assignments/1')
verified = dict(template, key='synthetic/designated', title='Synthetic scoped effective DDL',
                due_epoch=now + 5400, source_due=now + 5400,
                due_basis='effective_user_due', deadline_authoritative=True,
                deadline_applicability='VERIFIED', deadline_needs_review=False,
                bucket='soon', status='todo')
verified['deadline_authority'] = {
    'schema': 'campuskeep.deadline-authority.v1', 'scope': 'designated_assignment_only',
    'authoritative': True, 'outcome': 'AUTHORITATIVE_EFFECTIVE_DDL', 'blockers': [],
    'identity': {'status': 'CURRENT'}, 'enrollment': {'status': 'CURRENT'},
    'expires_at': iso(now + 3600)}
rows.append(verified)
print(json.dumps({'token': 'synthetic-task-token', 'tasks': rows,
                  'courses': [{'course': 'DEMO1001'}, {'course': 'DEMO2001'}],
                  'news': [], 'announcements': [], 'decks': [], 'lectures': [], 'jobs': [],
                  'health': {'RUN_RESULT': {'status': 'success', 'errors': []},
                             'SOURCE_GENERATION': {'at': iso(now)},
                             'LAST_COMPLETED_RUN': {}, 'CLOUD_RESULT': {}, 'SCHEDULE_STATE': {}},
                  'reminders': {'status': 'unknown'}, 'native_available': False}, ensure_ascii=False))
