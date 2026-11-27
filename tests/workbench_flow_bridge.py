"""One disposable workbench for UI and full offline user flows; no real data."""
import datetime as dt
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from unittest.mock import patch

fixture = Path(sys.argv[1])
assert fixture.parent == Path('/private/tmp') and fixture.name.startswith('campuskeep-flow-browser-')
fixture.mkdir(exist_ok=True)
mode = sys.argv[2]
repo = Path(__file__).resolve().parents[1]
if mode == 'init':
    # Reuse the already guarded canonical-shaped local download initializer.
    subprocess.run([sys.executable, '-B', str(repo / 'tests/local_files_browser_bridge.py'), str(fixture), 'init'], check=True, stdout=subprocess.DEVNULL)
config = fixture / 'fixture-config.json'
assert config.is_file()
os.environ['CAMPUSKEEP_CONFIG'] = str(config)
sys.path.insert(0, str(repo / 'src'))
import keychain_setup
import reminder_export
import reminder_preferences
import sync
import ui_preferences
from workbench_server import Workbench
from module_registry import documentation_page
root = fixture / 'data'
attempts = []
commands = []
def deny(*args, **kwargs):
    attempts.append('forbidden_external_operation')
    raise AssertionError('Only offline flow fixtures are allowed')
def mocked_open(command, **kwargs):
    assert command[0] == '/usr/bin/open'
    assert Path(command[-1]).is_relative_to(root / 'courses')
    commands.append(command)
    return subprocess.CompletedProcess(command, 0)
iso = lambda epoch: dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat()
with ExitStack() as guard:
    for target, name in [(socket, 'socket'), (socket, 'create_connection'), (subprocess, 'run'), (subprocess, 'Popen'), (urllib.request, 'urlopen'), (urllib.request.OpenerDirector, 'open'), (sync, 'credential'), (sync.API, 'request'), (sync.Sync, 'run'), (keychain_setup, 'read')]:
        guard.enter_context(patch.object(target, name, deny))
    guard.enter_context(patch('ui_preferences.base_dir', return_value=fixture / 'preferences'))
    wb = Workbench(root, fixture / 'recordings', '/missing-flow-fixture-helper')
    wb.token = 'isolated-flow-token'
    wb.recordings_snapshot = lambda: {'rows': [], 'error': None, 'state': 'ready'}
    if mode == 'init':
        now = int(time.time()); at = iso(now)
        index_path = root / 'assistant_shared/STUDY_INDEX.json'
        index = json.loads(index_path.read_text())
        index['courses'] = [
            {'scope': 'course_1', 'course_id': '1', 'course': 'DEMO1001', 'course_name': 'Introduction · Autumn offering', 'term': {'name': 'Autumn 2026'}},
            {'scope': 'course_2', 'course_id': '2', 'course': 'DEMO1001', 'course_name': 'Introduction · Spring offering', 'term': {'name': 'Spring 2027'}},
        ]
        generation = {'id': at, 'at': at, 'started_at': at, 'status': 'success', 'verified': True, 'valid_run_ids': [at]}
        index['source_generation'] = generation
        index['source_health'] = []
        with sqlite3.connect(root / 'history.sqlite3') as db:
            for item in index['items']:
                item.update(scope='course_1', course_id='1', course_name=index['courses'][0]['course_name'], term=index['courses'][0]['term'])
                if item['kind'] == 'assignments':
                    raw = json.loads(db.execute("SELECT body FROM objects WHERE kind='assignments' AND id='10'").fetchone()[0])
                    raw.update(due_at=iso(now + 7200), unlock_at=iso(now - 3600), lock_at=iso(now + 86400))
                    encoded = json.dumps(raw, ensure_ascii=False, sort_keys=True); digest = hashlib.sha256(encoded.encode()).hexdigest()
                    db.execute("UPDATE objects SET body=?,hash=? WHERE kind='assignments' AND id='10'", (encoded, digest))
                    item.update(due_at=raw['due_at'], unlock_at=raw['unlock_at'], lock_at=raw['lock_at'], source_object_hash=digest)
            assignment = {'id': 11, 'name': 'Spring assignment with a very long title ' * 6, 'description': 'Spring source, no attachment', 'due_at': iso(now + 10800), 'submission': {'workflow_state': 'submitted'}}
            encoded = json.dumps(assignment, ensure_ascii=False, sort_keys=True); digest = hashlib.sha256(encoded.encode()).hexdigest()
            db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?)', ('course_2', 'assignments', '11', encoded, digest, at, None, 'visible', 'synthetic_flow'))
            index['items'].append({'key': 'course_2/assignments/11', 'scope': 'course_2', 'course_id': '2', 'course': 'DEMO1001', 'course_name': index['courses'][1]['course_name'], 'term': index['courses'][1]['term'], 'kind': 'assignments', 'title': assignment['name'], 'text': assignment['description'], 'due_at': assignment['due_at'], 'source': 'https://canvas.example/courses/2/assignments/11', 'source_object_hash': digest, 'source_last_seen': at, 'last_seen': at, 'submission': assignment['submission'], 'enrollments': [{'enrollment_state': 'active'}]})
            for cid in ('1', '2'):
                index['source_health'].append({'scope': 'course_' + cid, 'endpoint': 'assignments', 'status': 'unknown', 'checked': at, 'last_success': None})
        index_path.write_text(json.dumps(index))
        (root / 'SOURCE_GENERATION.json').write_text(json.dumps(generation))
        (root / 'RUN_RESULT.json').write_text(json.dumps({'at': at, 'source_generation_id': at, 'status': 'success', 'errors': []}))
        for name, title, due in [('early', 'Personal study plan', now + 3600), ('later', 'Later personal plan', now + 14400), ('ambiguous', 'Manual course label without enrollment identity', None)]:
            wb.store.save_state('manual/' + name, {'title': title, 'course': 'DEMO1001' if name == 'ambiguous' else '', 'due_epoch': due, 'status': 'todo', 'native_enabled': True, 'note': '', 'source': '', 'policy': {'category': 'routine', 'label': '日常学习', 'level': 'normal', 'evidence': []}})
    elif mode == 'bad_index':
        (root/'assistant_shared/STUDY_INDEX.json').write_text('[]')
    elif mode == 'corrupt':
        (root / 'history.sqlite3').write_bytes(b'corrupt offline source')
    elif mode == 'stale':
        p = root / 'SOURCE_GENERATION.json'; value = json.loads(p.read_text()); value['at'] = iso(time.time() - 8 * 3600); p.write_text(json.dumps(value))
    elif mode == 'trust':
        value = json.loads(sys.stdin.read() or '{}'); status = value.get('status')
        assert status in ('CURRENT','STALE','UNKNOWN','DEGRADED')
        observation = iso(time.time() - 8 * 3600 if status == 'STALE' else time.time())
        generation = {'id': observation, 'at': observation, 'started_at': observation, 'status': 'partial_failure' if status == 'DEGRADED' else 'success', 'verified': True, 'valid_run_ids': [observation]}
        p=root/'assistant_shared/STUDY_INDEX.json';index=json.loads(p.read_text());index['source_generation']=generation;index['source_health']=[]
        with sqlite3.connect(root/'history.sqlite3') as db:
            for item in index['items']:
                scope=item['key'].split('/')[0];kind=item['kind'];oid=item['key'].split('/')[-1]
                db.execute('UPDATE objects SET last_seen=? WHERE scope=? AND kind=? AND id=?',(observation,scope,kind,oid))
                item.update(last_seen=observation,source_last_seen=observation)
                proof={'status':'unconfirmed' if status=='UNKNOWN' else 'current','confirmed_in_generation':status!='UNKNOWN','source_generation_id':observation,'endpoint':kind,'observation_at':observation,'item_last_seen':observation,'checked':observation,'last_success':observation}
                item['source_confirmation']=proof
                if kind=='assignments':item['submission_confirmation']=dict(proof)
                index['source_health'].append({'scope':scope,'endpoint':kind,'status':'unknown' if status=='UNKNOWN' else 'limited' if status=='DEGRADED' else 'ok','checked':observation,'last_success':None if status=='UNKNOWN' else observation})
        # One coverage row per exact scope/endpoint; no authority or admission data.
        index['source_health']=list({(r['scope'],r['endpoint']):r for r in index['source_health']}.values())
        p.write_text(json.dumps(index));(root/'SOURCE_GENERATION.json').write_text(json.dumps(generation));(root/'RUN_RESULT.json').write_text(json.dumps({'at':observation,'source_generation_id':observation,'status':generation['status'],'errors':[['course_1','assignments','HTTP_403']] if status=='DEGRADED' else []}))
    elif mode == 'empty':
        with wb.store.db() as db:
            db.execute('DELETE FROM task_state')
        with sqlite3.connect(root / 'history.sqlite3') as db:
            db.execute('DELETE FROM objects'); db.execute('DELETE FROM downloads'); db.execute('DELETE FROM changes')
        (root / 'assistant_shared/STUDY_INDEX.json').write_text(json.dumps({'courses': [], 'items': [], 'source_health': []}))
    payload = value if mode == 'trust' else json.loads(sys.stdin.read() or '{}')
    if mode == 'doc':
        key=payload.get('key');html=documentation_page(key,repo/'src');result={'status':'AVAILABLE' if html is not None else 'NOT_FOUND','html':html.decode() if html is not None else None}
    elif mode == 'settings': result = wb.settings_overview()
    elif mode == 'preferences': result = ui_preferences.snapshot()
    elif mode == 'save_preferences': result = ui_preferences.save(payload)
    elif mode == 'policy': result = reminder_preferences.snapshot()
    elif mode == 'save_policy': result = reminder_preferences.save(payload)
    elif mode == 'preview': result = wb.reminders_preview()
    elif mode == 'plan': result = wb.bridge.plan()
    elif mode == 'action':
        try:
            with patch('workbench_server.subprocess.run', side_effect=mocked_open):result=wb.action(payload)
            result={'value':result,'mocked_native_commands':commands}
        except (ValueError,OSError):result={'error':'fixture_action_rejected','mocked_native_commands':commands}
    else: result = wb.overview()
    assert not attempts
    print(json.dumps(result, ensure_ascii=False))
