"""Offline regressions for Wave 12A: action_priority, student_state, workflow, classroom, server & material-ledger API."""
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import action_priority
import assignment_workflow
import classroom_library
import student_state
import workbench_server
from workbench_store import Store


class Wave12AActionPriorityTests(unittest.TestCase):
    def test_notice_followup_uses_due_epoch_and_completes_when_marked_done(self):
        clock = 1_760_000_000.0
        todo_notice = {
            'key': 'notice/course_101/announcements/7',
            'kind': 'notice_followup',
            'status': 'todo',
            'due_epoch': clock + 3600 * 12,
            'source_due': None,
        }
        proj = action_priority.project(todo_notice, clock)
        self.assertEqual(proj['action_class'], 'near_deadline')
        self.assertEqual(proj['task_view']['primary'], 'pending')
        self.assertEqual(proj['task_view']['canvas_label'], '公告核对目标')
        self.assertFalse(proj['task_view']['needs_verification'])
        self.assertNotIn('source_not_current', proj['action_reasons'])
        self.assertNotIn('submission_unknown', proj['action_reasons'])

        done_notice = dict(todo_notice, status='done')
        done_proj = action_priority.project(done_notice, clock)
        self.assertEqual(done_proj['action_class'], 'complete')
        self.assertEqual(done_proj['task_view']['primary'], 'all')
        self.assertEqual(done_proj['task_view']['legacy_group'], 'complete')
        self.assertFalse(done_proj['home_visible'])
        self.assertTrue(done_proj['task_view']['strike_title'])


class Wave12AStudentStateTests(unittest.TestCase):
    def test_observations_isolates_corrupt_row_and_verifies_subsequent_course(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db_path = root / 'history.sqlite3'
            db = sqlite3.connect(db_path)
            db.executescript('''
                CREATE TABLE objects(scope TEXT, kind TEXT, id TEXT, body TEXT, hash TEXT, last_seen TEXT, state TEXT);
                CREATE TABLE rc2_source_evidence(run TEXT, scope TEXT, body TEXT);
                CREATE TABLE assignment_bindings(scope TEXT, kind TEXT, id TEXT, object_hash TEXT, run TEXT, snapshot_hash TEXT, raw_index INTEGER);
                CREATE TABLE observation_times(run TEXT, scope TEXT, kind TEXT, observed_at TEXT);
                CREATE TABLE observations(run TEXT, scope TEXT, kind TEXT, snapshot_hash TEXT);
                CREATE TABLE observation_coverage(run TEXT, scope TEXT, kind TEXT, complete INTEGER);
            ''')
            origin = 'https://canvas.example.edu'
            # Row 1: bad scope + null evidence (previously broke loop / threw AttributeError)
            bad_body = json.dumps({'id': 1, 'name': 'Bad'})
            bad_hash = hashlib.sha256(bad_body.encode()).hexdigest()
            db.execute("INSERT INTO objects VALUES('course_bad','assignments','1',?,?,'2026-01-01T00:00:00Z','active')", (bad_body, bad_hash))
            db.execute("INSERT INTO assignment_bindings VALUES('course_bad','assignments','1',?,'run0',?,0)", (bad_hash, '0'*64))

            # Row 2: valid course_2 with null evidence (AttributeError guard)
            c2_body = json.dumps({'id': 2, 'name': 'NullEv'})
            c2_hash = hashlib.sha256(c2_body.encode()).hexdigest()
            snap2 = 'a' * 64
            db.execute("INSERT INTO objects VALUES('course_2','assignments','2',?,?,'2026-01-01T00:00:00Z','active')", (c2_body, c2_hash))
            db.execute("INSERT INTO assignment_bindings VALUES('course_2','assignments','2',?,'run2',?,0)", (c2_hash, snap2))
            db.execute("INSERT INTO rc2_source_evidence VALUES('run2','course_2','null')")
            db.execute("INSERT INTO observation_times VALUES('run2','course_2','assignments','2026-01-01T00:00:00Z')")
            db.execute("INSERT INTO observations VALUES('run2','course_2','assignments',?)", (snap2,))
            db.execute("INSERT INTO observation_coverage VALUES('run2','course_2','assignments',1)")

            # Row 3: completely valid course_3 assignment that MUST still verify!
            good_obj = {'id': 3, 'name': 'Valid HW', 'submission': {'workflow_state': 'submitted'}}
            good_body = json.dumps(good_obj)
            good_hash = hashlib.sha256(good_body.encode()).hexdigest()
            snap_bytes = json.dumps([good_obj]).encode()
            snap_hash = hashlib.sha256(snap_bytes).hexdigest()
            snap_dir = root / 'raw' / 'course_3' / 'assignments'
            snap_dir.mkdir(parents=True, exist_ok=True)
            (snap_dir / f'{snap_hash}.json').write_bytes(snap_bytes)
            ev3 = {
                'authenticated_profile_id': 42,
                'confirmed_courses': [3],
                'assignment_contract': {
                    'version': 'rc52', 'submission_included': True,
                    'override_assignment_dates': True, 'principal_stable': True, 'principal_id': 42,
                },
                'requests': [
                    {'url': f'{origin}/api/v1/users/self/profile', 'status': 200, 'sha256': '1'*64, 'observed_at': '2026-01-01T00:00:00Z'},
                    {'url': f'{origin}/api/v1/courses/3/assignments?override_assignment_dates=true&include[]=submission', 'status': 200, 'sha256': '2'*64, 'observed_at': '2026-01-01T00:00:01Z'},
                    {'url': f'{origin}/api/v1/users/self/profile', 'status': 200, 'sha256': '3'*64, 'observed_at': '2026-01-01T00:00:02Z'},
                ],
            }
            db.execute("INSERT INTO objects VALUES('course_3','assignments','3',?,?,'2026-01-01T00:00:01Z','active')", (good_body, good_hash))
            db.execute("INSERT INTO assignment_bindings VALUES('course_3','assignments','3',?,'run3',?,0)", (good_hash, snap_hash))
            db.execute("INSERT INTO rc2_source_evidence VALUES('run3','course_3',?)", (json.dumps(ev3),))
            db.execute("INSERT INTO observation_times VALUES('run3','course_3','assignments','2026-01-01T00:00:01Z')")
            db.execute("INSERT INTO observations VALUES('run3','course_3','assignments',?)", (snap_hash,))
            db.execute("INSERT INTO observation_coverage VALUES('run3','course_3','assignments',1)")
            db.commit()
            db.close()

            # Also test corrupt non-dict DESKTOP_SYNC.json does not crash
            (root / 'DESKTOP_SYNC.json').write_text('null', encoding='utf-8')

            records = student_state.observations(root, origin)
            self.assertFalse(records['course_bad/assignments/1']['verified'])
            self.assertFalse(records['course_2/assignments/2']['verified'])
            self.assertTrue(records['course_3/assignments/3']['verified'])
            self.assertEqual(records['course_3/assignments/3']['principal'], 42)


class Wave12AAssignmentWorkflowTests(unittest.TestCase):
    def test_failed_second_entry_does_not_poison_first_pdf_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            slides = root / 'assistant_shared' / 'slides'
            slides.mkdir(parents=True)
            pdf = root / 'doc1.pdf'
            pdf.write_bytes(b'%PDF-1.4 dummy')
            idx = slides / 'course_1_10_123456789012.json'
            idx.write_text('{}', encoding='utf-8')
            idx_st = idx.lstat()
            file_st = pdf.lstat()
            valid_key = (
                str(root), 'course_1/files/10', '123456789012abcd', 'h1',
                idx_st.st_mtime_ns, idx_st.st_size,
                file_st.st_mtime_ns, file_st.st_size, file_st.st_ino,
            )
            cached_val = {'file_key': 'course_1/files/10', 'status': 'VERIFIED_LOCAL_TEXT'}
            old_cache = dict(assignment_workflow._ATTACHMENT_REQ_CACHE)
            assignment_workflow._ATTACHMENT_REQ_CACHE.clear()
            assignment_workflow._ATTACHMENT_REQ_CACHE[valid_key] = cached_val
            try:
                catalog = SimpleNamespace(bindings={'course_1/files/10': {'path': str(pdf), 'hash': 'h1'}})
                attachments = {
                    'entries': [
                        {'status': 'AVAILABLE', 'filename': 'a.pdf', 'scope': 'course_1', 'file_id': '10', 'version': '123456789012abcd', 'key': 'course_1/files/10'},
                        # Second entry lacks 'version' -> triggers KeyError on line 300 BEFORE cache_key is computed
                        {'status': 'AVAILABLE', 'filename': 'b.pdf', 'scope': 'course_1', 'file_id': '11', 'key': 'course_1/files/11'},
                    ]
                }
                res = assignment_workflow.attachment_requirements(root, attachments, 'https://canvas.example.edu', catalog=catalog)
                self.assertEqual(res, [cached_val])
                # First entry's cache MUST NOT have been clobbered to None!
                self.assertEqual(assignment_workflow._ATTACHMENT_REQ_CACHE[valid_key], cached_val)
            finally:
                assignment_workflow._ATTACHMENT_REQ_CACHE.clear()
                assignment_workflow._ATTACHMENT_REQ_CACHE.update(old_cache)


class Wave12AClassroomLibraryTests(unittest.TestCase):
    def test_nonstandard_chunk_and_empty_lecture_start_do_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            store = Store(root)
            lib = classroom_library.Library(root, root / 'recordings', store)
            run = root / 'run1'
            chunks = run / '分段'
            chunks.mkdir(parents=True)
            (chunks / 'chunk_0.json').write_text(json.dumps({'segments': [{'start': 1.0, 'end': 5.0, 'text': 'hello'}]}), encoding='utf-8')
            (chunks / 'chunk_01_bak.json').write_text('{}', encoding='utf-8')
            (chunks / 'chunk_tmp.json').write_text('{}', encoding='utf-8')
            segs = lib.segments({'run': str(run), 'source': str(root / 'lec.m4a')})
            self.assertEqual(len(segs), 1)
            self.assertEqual(segs[0]['text'], 'hello')

            # Empty existing GPT_LECTURE_START.md in assistant_shared/classroom should not crash export(cloud=True)
            empty_dir = root / 'assistant_shared' / 'classroom' / 'empty_lec'
            empty_dir.mkdir(parents=True)
            (empty_dir / 'GPT_LECTURE_START.md').write_text('', encoding='utf-8')
            fake_analysis = {
                'lecture': {
                    'id': 'lec2', 'course': 'CS101', 'title': 'Lecture 2',
                    'coverage_text': '00:05 / 00:05', 'recorded_date': '2026-01-01',
                    'source': str(root / 'lec.m4a'), 'source_sha256': None,
                },
                'windows': [],
                'notes': {},
            }
            with patch.object(lib, 'analyze', return_value=fake_analysis):
                out = lib.export('lec2', cloud=True)
            self.assertTrue(out['cloud_queued'])
            index_text = (root / 'assistant_shared' / 'CLASSROOM_INDEX.md').read_text(encoding='utf-8')
            self.assertIn('empty_lec', index_text)
            self.assertIn('CS101 · Lecture 2', index_text)


class Wave12AWorkbenchServerTests(unittest.TestCase):
    def _make_handler(self, path, wb, server=None, method='GET', body_bytes=b''):
        h = workbench_server.Handler.__new__(workbench_server.Handler)
        h.path = path
        h.headers = {
            'Host': '127.0.0.1:18591',
            'Origin': 'http://127.0.0.1:18591',
            'X-Canvas-Study-Token': wb.token,
            'Content-Length': str(len(body_bytes)),
        }
        h.rfile = io.BytesIO(body_bytes)
        h.server = server or SimpleNamespace(wb=wb, no_background=True, _state_epoch=0, server_port=18591)
        replies = []
        h.reply = lambda code, body, mime='application/json; charset=utf-8': replies.append((code, body))
        h.reply_state = lambda entry: replies.append((200, json.loads(entry[0].decode('utf-8'))))
        return h, replies

    def test_material_ledger_route_works_in_offline_rc_and_validates_course(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            wb = SimpleNamespace(root=root, token='tok-test')
            with patch.object(workbench_server, 'OFFLINE_RC', True):
                h_bad, rep_bad = self._make_handler('/api/material-ledger?course=../etc', wb)
                h_bad.do_GET()
                self.assertEqual(rep_bad, [(400, {'error': 'invalid_course_scope'})])

                h_ok, rep_ok = self._make_handler('/api/material-ledger?course=course_101', wb)
                h_ok.do_GET()
                self.assertEqual(len(rep_ok), 1)
                self.assertEqual(rep_ok[0][0], 200)
                self.assertEqual(rep_ok[0][1]['status'], 'empty')
                self.assertIn('summary', rep_ok[0][1])
                self.assertIn('courses', rep_ok[0][1])

    def test_post_action_rejects_non_dict_json_with_400(self):
        wb = SimpleNamespace(root=Path('/tmp'), token='tok-test', action=lambda b: {'ok': True})
        for raw in (b'[]', b'null', b'123', b'"str"'):
            h, replies = self._make_handler('/api/action', wb, method='POST', body_bytes=raw)
            h.do_POST()
            self.assertEqual(replies, [(400, {'error': 'invalid_action_body'})])

    def test_api_state_bounded_retry_prevents_recursion_error(self):
        server = SimpleNamespace(no_background=True, _state_epoch=0, server_port=18591)
        calls = {'n': 0}

        def shifting_overview():
            calls['n'] += 1
            # Simulate continuous concurrent writes incrementing _state_epoch every time
            server._state_epoch += 1
            return {'ok': True, 'attempt': calls['n']}

        wb = SimpleNamespace(root=Path('/tmp'), token='tok-test', overview=shifting_overview)
        server.wb = wb
        h, replies = self._make_handler('/api/state', wb, server=server)
        h.do_GET()
        self.assertEqual(calls['n'], 3)
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0][0], 200)
        self.assertEqual(replies[0][1]['attempt'], 3)

    def test_reclaim_orphan_writer_rejects_wrong_root_and_non_campuskeep_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / 'data'
            logs = root.parent / 'logs'
            logs.mkdir(parents=True)
            rt = logs / 'runtime.json'
            # Wrong root_identity -> never kill
            rt.write_text(json.dumps({
                'pid': 999999, 'parent_pid': 999998,
                'root_identity': 'deadbeef',
            }), encoding='utf-8')
            with patch.object(workbench_server.os, 'kill') as kill_mock:
                self.assertFalse(workbench_server._reclaim_orphan_writer(root))
                kill_mock.assert_not_called()

            # Matching root_identity, dead parent, but PID reused by unrelated process -> never kill
            rt.write_text(json.dumps({
                'pid': 888888, 'parent_pid': 888887,
                'root_identity': workbench_server.path_identity(root),
            }), encoding='utf-8')
            with patch.object(workbench_server.os, 'kill', side_effect=ProcessLookupError) as kill_mock, \
                    patch.object(workbench_server.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='/Applications/Safari.app/Contents/MacOS/Safari')):
                self.assertFalse(workbench_server._reclaim_orphan_writer(root))
                # Only probed parent_pid with signal 0, NEVER sent SIGTERM to 888888
                for call in kill_mock.call_args_list:
                    self.assertNotEqual(call.args[0], 888888)


if __name__ == '__main__':
    unittest.main()
