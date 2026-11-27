"""Local file browser fixtures and mocked native actions; never user files."""
import datetime as dt
from contextlib import ExitStack
import hashlib
import json
import os
import sqlite3
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from unittest.mock import patch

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
from workbench_server import Workbench
from sync import safe
import sync
import keychain_setup

forbidden_attempts = []
def forbidden(*args, **kwargs):
    forbidden_attempts.append('external_operation')
    raise AssertionError('Only isolated local-file browser fixtures are permitted')

guards = ExitStack()
for target, name in [(socket, 'socket'), (socket, 'create_connection'),
                     (subprocess, 'run'), (subprocess, 'Popen'),
                     (urllib.request, 'urlopen'), (urllib.request.OpenerDirector, 'open'),
                     (sync, 'credential'), (sync.API, 'request'), (sync.Sync, 'run'),
                     (keychain_setup, 'read')]:
    guards.enter_context(patch.object(target, name, forbidden))

root = fixture / 'data'
root.mkdir(exist_ok=True)
mode = sys.argv[2]
if mode == 'init':
    stamp = dt.datetime.now(dt.timezone.utc).isoformat()
    db = sqlite3.connect(root / 'history.sqlite3')
    db.executescript('''
        CREATE TABLE objects(scope TEXT,kind TEXT,id TEXT,body TEXT,hash TEXT,
            last_seen TEXT,first_missing TEXT,state TEXT,reason TEXT);
        CREATE TABLE endpoints(scope TEXT,name TEXT,status TEXT,checked TEXT,last_success TEXT);
        CREATE TABLE downloads(scope TEXT,id TEXT,version TEXT,path TEXT,hash TEXT);
        CREATE TABLE changes(run TEXT,scope TEXT,kind TEXT,id TEXT,event TEXT,before TEXT,after TEXT);
    ''')
    def obj(scope, kind, oid, body, state='visible'):
        encoded = json.dumps(body, ensure_ascii=False, sort_keys=True)
        db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?)',
                   (scope, kind, str(oid), encoded, hashlib.sha256(encoded.encode()).hexdigest(),
                    stamp, None, state, 'synthetic_observation'))
        return hashlib.sha256(encoded.encode()).hexdigest()
    obj('account', 'known_courses', '1', {'id': 1, 'course_code': 'CS5489',
        'name': 'Synthetic files course', 'workflow_state': 'available',
        'enrollments': [{'enrollment_state': 'active'}]})
    obj('account', 'known_courses', '2', {'id': 2, 'course_code': 'CS5489', 'name': 'Synthetic files course', 'workflow_state': 'available', 'enrollments': [{'enrollment_state': 'active'}]})
    for fid, parent, name in [('10', None, 'Course root'), ('11', '10', 'Week 1'), ('12', '11', 'Labs')]:
        obj('course_1', 'folders', fid, {'id': int(fid), 'context_type': 'Course', 'context_id': 1, 'parent_folder_id': int(parent) if parent else None, 'name': name})
    obj('course_2', 'folders', '10', {'id': 10, 'context_type': 'Course', 'context_id': 2, 'parent_folder_id': None, 'name': 'Other course root'})
    decks = []
    for fid, name, state, download in [
        ('81', 'Lab.zip', 'visible', True),
        ('82', 'Instructions.docx', 'visible', True),
        ('83', 'Lecture.pdf', 'visible', True),
        ('84', 'Current version not downloaded.zip', 'visible', False),
        ('85', 'Retained old copy.txt', 'missing', True),
        ('86', 'Deleted local copy.txt', 'visible', True),
        ('87', '<img src=x onerror=bad()>.zip', 'visible', True)] + [(str(1000+i), 'Bulk %04d.zip' % i, 'visible', False) for i in range(2000)]:
        data = ('Synthetic original ' + fid).encode()
        body = {'id': int(fid), 'filename': name, 'display_name': name,
                'size': len(data), 'updated_at': stamp, **({'folder_id': 12} if fid != '82' else {})}
        version = hashlib.sha256(json.dumps({key: body.get(key) for key in
            ['id', 'updated_at', 'modified_at', 'size', 'filename']},
            ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        obj('course_1', 'files', fid, body, state)
        path = root / 'courses' / 'course_1' / 'files' / fid / version / safe(name)
        if download:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',
                ('course_1', fid, version, str(path), hashlib.sha256(data).hexdigest()))
            if fid == '86':
                path.unlink()
        if fid == '83':
            decks.append({'key': 'course_1/83', 'course': 'CS5489', 'name': name,
                          'version': version, 'state': state, 'last_seen': stamp,
                          'path': str(path), 'source': 'https://canvas.example/courses/1/files/83'})
            db.execute('INSERT INTO changes VALUES(?,?,?,?,?,?,?)',
                (stamp, 'course_1', 'files', '83', 'new', None, json.dumps(body)))
    obj('course_2', 'files', '81', {'id': 81, 'filename': 'Lab.zip', 'display_name': 'Lab.zip', 'updated_at': stamp, 'size': 0, 'folder_id': 10})
    assignment = {'id': 10, 'name': 'Task with ZIP attachment',
                  'description': '<a href="https://canvas.example/courses/1/files/81/download">Lab</a>',
                  'due_at': None, 'submission': {'workflow_state': 'unsubmitted'}}
    announcement = {'id': 22, 'title': 'Notice with document',
                    'message': '<a href="/courses/1/files/82">Instructions</a>', 'html_url': 'https://canvas.example/courses/1/announcements/22'}
    assignment_hash = obj('course_1', 'assignments', '10', assignment)
    announcement_hash = obj('course_1', 'announcements', '22', announcement)
    db.commit()
    db.close()
    shared = root / 'assistant_shared'
    shared.mkdir(exist_ok=True)
    (shared / 'STUDY_INDEX.json').write_text(json.dumps({
        'courses': [{'scope': 'course_1', 'course_id': '1', 'course': 'CS5489',
                     'course_name': 'Synthetic files course'}, {'scope': 'course_2', 'course_id': '2', 'course': 'CS5489', 'course_name': 'Synthetic files course'}],
        'decks': decks, 'source_health': [],
        'items': [{'key': 'course_1/assignments/10', 'scope': 'course_1',
                   'kind': 'assignments', 'title': assignment['name'], 'course': 'CS5489',
                   'text': 'Lab', 'source': 'https://canvas.example/courses/1/assignments/10',
                   'due_at': None, 'submission': assignment['submission'],
                   'last_seen': stamp, 'source_object_hash': assignment_hash, 'source_last_seen': stamp,
                   'enrollments': [{'enrollment_state': 'active'}]},
                  {'key': 'course_1/announcements/22', 'scope': 'course_1',
                   'kind': 'announcements', 'title': announcement['title'],
                   'course': 'CS5489', 'text': 'Instructions',
                   'last_seen': stamp, 'source_object_hash': announcement_hash, 'source_last_seen': stamp,
                   'source': announcement['html_url']}]}))
    (root / 'LAST_COMPLETED_RUN.json').write_text(json.dumps({'at': stamp}))
elif mode == 'settings':
    pass
elif mode == 'corrupt':
    (root / 'history.sqlite3').write_bytes(b'corrupt fixture database')
elif mode == 'modify':
    paths = list((root / 'courses/course_1/files/81').glob('*/*'))
    assert len(paths) == 1
    paths[0].write_bytes(b'changed local contents')
elif mode == 'change-association':
    with sqlite3.connect(root / 'history.sqlite3') as db:
        raw = json.loads(db.execute("SELECT body FROM objects WHERE kind='assignments' AND id='10'").fetchone()[0])
        raw['description'] = '<a href="https://canvas.example/courses/1/files/82/download">Lab</a>'
        encoded = json.dumps(raw, ensure_ascii=False, sort_keys=True)
        db.execute("UPDATE objects SET body=?, hash=? WHERE kind='assignments' AND id='10'",
                   (encoded, hashlib.sha256(encoded.encode()).hexdigest()))
elif mode == 'unbind-index':
    index_path = root / 'assistant_shared' / 'STUDY_INDEX.json'
    index = json.loads(index_path.read_text())
    for item in index['items']:
        item.pop('source_object_hash', None)
        item.pop('source_last_seen', None)
    index_path.write_text(json.dumps(index))

wb = Workbench(root, fixture / 'recordings', '/missing-test-native-helper')
wb.recordings_snapshot = lambda: {'rows': [], 'error': None, 'state': 'ready'}
if mode == 'action':
    payload = json.loads(sys.stdin.read())
    invocations = []
    def fake_open(command, **kwargs):
        invocations.append(command)
        return subprocess.CompletedProcess(command, 0)
    try:
        with patch('workbench_server.subprocess.run', side_effect=fake_open):
            value = wb.action(payload)
        print(json.dumps({'value': value, 'mocked_native_commands': invocations}, ensure_ascii=False))
    except (ValueError, OSError) as error:
        print(json.dumps({'error': str(error), 'mocked_native_commands': invocations}, ensure_ascii=False))
elif mode == 'settings':
    import ui_preferences
    with patch.object(ui_preferences, 'base_dir', lambda: fixture):
        print(json.dumps(wb.settings_overview(), ensure_ascii=False))
else:
    result = wb.overview()
    result['fixture_forbidden_attempts'] = forbidden_attempts
    print(json.dumps(result, ensure_ascii=False))
guards.close()
