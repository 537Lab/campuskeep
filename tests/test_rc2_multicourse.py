"""Synthetic RC2-P2a integration and failure acceptance. No live credentials."""
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(REPO / 'tools'), str(REPO / 'src')]
from run_rc2_mock import fixture, ORIGIN


class IndependentMockTransport:
    """Independent URL-keyed mock; no SyntheticHTTP inheritance or fallback."""
    mode = 'synthetic'

    def __init__(self, responses):
        self.calls = []
        self.routes = {}
        for response in responses:
            self.routes.setdefault(response.url, []).append(response)

    def send(self, request):
        self.calls.append(dict(request))
        return self.routes[request['url']].pop(0)


class Multicourse(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='rc2-p2a-', dir='/private/tmp')
        self.addCleanup(self.temp.cleanup)
        self.outer = Path(self.temp.name)
        self.old_env = os.environ.get('CAMPUSKEEP_CONFIG')
        self.addCleanup(self.restore_env)
        self.old_tempdir = tempfile.tempdir
        self.addCleanup(setattr, tempfile, 'tempdir', self.old_tempdir)
        self.session, self.http, self.root = fixture(self.outer)
        self.data = self.root / 'data'
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden'))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.formal = self.outer / 'formal-sentinel'
        (self.formal / 'preserve.txt').write_text('untouched')
        self.addCleanup(self.assert_formal)

    def restore_env(self):
        if self.old_env is None:
            os.environ.pop('CAMPUSKEEP_CONFIG', None)
        else:
            os.environ['CAMPUSKEEP_CONFIG'] = self.old_env

    def assert_formal(self):
        self.assertEqual((self.formal / 'preserve.txt').read_text(), 'untouched')
        self.assertEqual(sorted(p.name for p in self.formal.iterdir()), ['preserve.txt'])

    def change(self, index, **values):
        responses = list(self.http.responses)
        responses[index] = replace(responses[index], **values)
        self.http.responses = tuple(responses)

    def execute(self):
        return self.session.admit().execute()

    def ledger(self):
        path = self.outer / 'control' / ('rc2-attempt-' + self.session._auth.attempt_id + '.sqlite3')
        with sqlite3.connect(path) as db:
            return db.execute('SELECT n,request,receipt,state FROM requests ORDER BY n').fetchall(), db.execute('SELECT state FROM attempt').fetchone()[0]

    def count(self, scope):
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            return db.execute('SELECT count(*) FROM objects WHERE scope=?', (scope,)).fetchone()[0]

    def checkpoints(self):
        return json.loads((self.data / 'SYNC_CHECKPOINT.json').read_text())['scopes']

    def failed(self, expected_gets):
        result = self.execute()
        self.assertEqual(result['status'], 'failed', result)
        self.assertFalse(result['online_success'])
        self.assertEqual(result['canvas_requests'], 0)
        self.assertEqual(result['mock_gets'], expected_gets)
        self.assertEqual(len(self.http.calls), expected_gets)
        requests, state = self.ledger()
        self.assertEqual(len(requests), expected_gets)
        self.assertEqual(state, 'failed')
        self.assertFalse((self.data / 'SOURCE_GENERATION.json').exists())
        self.assertFalse((self.data / 'RUN_RESULT.json').exists())
        self.assertEqual(json.loads((self.data / 'OFFLINE_REPLAY.json').read_text())['status'], 'failed')
        return result

    def test_two_rounds_twenty_shared_reservations_and_workbench(self):
        from workbench_store import Store as Workbench, epoch
        user = Workbench(self.data)
        personal_goal = epoch('2035-02-22T10:00:00Z')
        user.save_state('course_991/assignments/9911', {'status': 'doing', 'note': 'private note',
                       'personal_due': personal_goal, 'personal_due_override': True})
        user.set_setting('seen_news', ['keep'])
        result = self.execute()
        self.assertEqual(result['status'], 'complete_mock', result)
        self.assertEqual(len(result['courses']), 4)
        requests, state = self.ledger()
        self.assertEqual(state, 'complete')
        self.assertEqual([r[0] for r in requests], list(range(1, 21)))
        planned = [json.loads(r[1]) for r in requests]
        self.assertEqual(sum(r['family'] == 'profile' for r in planned), 2)
        self.assertEqual(sum(r['family'] == 'discovery' for r in planned), 2)
        self.assertTrue(all(r['method'] == 'GET' for r in planned))
        self.assertEqual(len([r for r in planned if r['scope'] != 'account']), 16)
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            self.assertEqual(db.execute('SELECT count(*) FROM changes WHERE run LIKE "%r2-%"').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM objects WHERE kind="known_courses"').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM rc2_source_evidence').fetchone()[0], 4)
            for body, in db.execute('SELECT body FROM rc2_source_evidence'):
                for receipt in json.loads(body):
                    self.assertEqual(receipt['url'], receipt['response_url'])
                    self.assertEqual(receipt['expected_principal'], receipt['response_principal'])
                    self.assertTrue(receipt.get('pagination_complete'))
                    raw = self.root / receipt['raw_path']
                    import c1_preflight as g
                    self.assertEqual(g.digest(raw.read_bytes()), receipt['response_sha256'])
        tasks = user.tasks()
        self.assertEqual(len(tasks), 4)
        self.assertEqual({t['course'] for t in tasks}, {'TEST991', 'TEST992'})
        self.assertTrue(all(t['test_data'] and not t['deadline_authoritative'] for t in tasks))
        self.assertTrue(all(t['source_confirmation_status'] != 'current' for t in tasks))
        self.assertEqual(user.task_states()['course_991/assignments/9911']['note'], 'private note')
        self.assertEqual(user.task_states()['course_991/assignments/9911']['status'], 'doing')
        self.assertEqual(user.task_states()['course_991/assignments/9911']['personal_due'], personal_goal)
        personal_task = next(t for t in tasks if t['key'] == 'course_991/assignments/9911')
        self.assertEqual(personal_task['due_epoch'], personal_goal)
        self.assertEqual(personal_task['due_basis'], 'personal_due_override')
        self.assertEqual(personal_task['recorded_source_due_at'], '2035-02-20T10:00:00Z')
        self.assertEqual(user.setting('seen_news'), ['keep'])
        self.assertEqual(set(self.checkpoints()), {'course_991', 'course_992'})
        with self.assertRaises(Exception):
            self.session.execute()
        self.assertEqual(len(self.http.calls), 20)

    def test_each_dispatch_is_reserved_before_send(self):
        from rc2_multicourse import SyntheticHTTP
        original = SyntheticHTTP.send
        def inspect(http, request):
            rows, state = self.ledger()
            self.assertEqual(len(rows), len(http.calls) + 1)
            self.assertEqual(rows[-1][3], 'reserved')
            self.assertEqual(state, 'inflight')
            return original(http, request)
        # Bind this test transport before admission, as a trusted synthetic hook.
        with patch.object(SyntheticHTTP, 'send', inspect):
            from rc2_multicourse import MulticourseSession
            old = self.session
            self.session = MulticourseSession(old._auth, old._binding, self.http, old.plan_path, old.plan_sha)
            self.assertEqual(self.execute()['mock_gets'], 20)

    def test_http_failure_counts_and_preserves_other_course(self):
        self.change(6, status=503)
        self.failed(7)
        self.assertEqual(self.count('course_991'), 4)
        self.assertEqual(self.count('course_992'), 0)
        self.assertEqual(set(self.checkpoints()), {'course_991'})

    def test_failed_second_page_never_commits_first_page(self):
        self.change(7, status=500)
        self.failed(8)
        self.assertEqual(self.count('course_992'), 0)
        self.assertNotIn('course_992', self.checkpoints())

    def test_second_round_course_failure_keeps_last_success_and_other_checkpoint(self):
        self.change(17, status=503)
        self.failed(18)
        self.assertEqual(self.count('course_991'), 4)
        self.assertEqual(self.count('course_992'), 4)
        self.assertEqual(set(self.checkpoints()), {'course_991'})
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            last_seen = db.execute('SELECT DISTINCT last_seen FROM objects WHERE scope="course_992"').fetchall()
        self.assertEqual(last_seen, [('2035-01-01T00:00:00+00:00',)])

    def test_third_page_stops_without_dispatch_or_complete_list(self):
        base = self.http.responses[7].url.replace('&page=2', '')
        self.change(7, link=f'<{base}&page=3>; rel="next"')
        self.failed(8)
        self.assertEqual(self.count('course_992'), 0)

    def test_cross_origin_pagination_rejected(self):
        self.change(2, link='<https://evil.invalid/api/v1/courses/991/assignments?per_page=10&page=2>; rel="next"')
        self.failed(3)
        self.assertEqual(self.count('course_991'), 0)

    def test_relative_http_and_wrong_scope_pagination_rejected(self):
        links = ['</api/v1/courses/991/assignments?per_page=10&page=2>; rel="next"',
                 '<http://canvas.example.invalid/api/v1/courses/991/assignments?per_page=10&page=2>; rel="next"',
                 '<https://canvas.example.invalid/api/v1/courses/992/assignments?per_page=10&page=2>; rel="next"',
                 '<https://canvas.example.invalid/api/v1/courses/991/assignments?per_page=100&page=2>; rel="next"',
                 '<https://canvas.example.invalid/api/v1/courses/991/assignments?per_page=10&page=2&page=2>; rel="next"']
        for index, link in enumerate(links):
            with self.subTest(link=link):
                if index:
                    self.session, self.http, _ = fixture(self.outer, 'pagination-' + str(index), root=self.root)
                self.change(2, link=link)
                self.failed(3)

    def test_401_timeout_redirect_and_malformed_json_terminal(self):
        from rc2_multicourse import SyntheticResponse
        cases = [replace(self.http.responses[0], status=401), TimeoutError(),
                 replace(self.http.responses[0], status=302), replace(self.http.responses[0], body=b'{')]
        for index, response in enumerate(cases):
            with self.subTest(case=index):
                if index:
                    self.session, self.http, _ = fixture(self.outer, 'terminal-' + str(index), root=self.root)
                self.http.responses = (response,) + self.http.responses[1:]
                self.failed(1)
                with self.assertRaises(Exception):
                    self.session.execute()

    def test_response_url_and_principal_binding(self):
        for index, fields in enumerate(({'url': ORIGIN + '/wrong'}, {'principal': 99}, {'body': b'{"id":99}'})):
            with self.subTest(fields=fields):
                if index:
                    self.session, self.http, _ = fixture(self.outer, 'identity-' + str(index), root=self.root)
                self.change(0, **fields)
                self.failed(1)

    def test_missing_course_does_not_expand_discovery(self):
        self.change(1, body=b'[{"id":991}]')
        self.failed(2)
        self.assertEqual(set(self.checkpoints()), set())

    def test_cross_course_payload_and_source_origin_rejected(self):
        for index, fields in enumerate(({'course_id': 992}, {'html_url': 'https://evil.invalid/courses/991/assignments/9911'})):
            with self.subTest(fields=fields):
                if index:
                    self.session, self.http, _ = fixture(self.outer, 'source-' + str(index), root=self.root)
                rows = json.loads(self.http.responses[2].body)
                rows[0].update(fields)
                self.change(2, body=json.dumps(rows).encode())
                self.failed(3)

    def test_duplicate_identity_across_pages_atomic(self):
        self.change(3, body=self.http.responses[2].body)
        self.failed(4)
        self.assertEqual(self.count('course_991'), 0)

    def test_observation_required_and_no_mtime_fallback(self):
        for index, observed in enumerate(('', '2035-01-01T00:00:00', 'invalid')):
            with self.subTest(observed=observed):
                if index:
                    self.session, self.http, _ = fixture(self.outer, 'clock-' + str(index), root=self.root)
                self.change(0, observed_at=observed)
                self.failed(1)

    def test_old_observation_cannot_roll_back_due_or_checkpoint(self):
        self.session, self.http, _ = fixture(self.outer, 'new-version', root=self.root, time_offset=4)
        self.assertEqual(self.execute()['status'], 'complete_mock')
        self.session, self.http, _ = fixture(self.outer, 'old-version', root=self.root)
        rows = json.loads(self.http.responses[2].body)
        rows[0]['due_at'] = '2030-01-01T00:00:00Z'
        self.change(2, body=json.dumps(rows).encode())
        self.failed(6)
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            body = json.loads(db.execute('SELECT body FROM objects WHERE scope="course_991" AND kind="assignments" AND id="9911"').fetchone()[0])
        self.assertEqual(body['due_at'], '2035-02-20T10:00:00Z')
        self.assertNotIn('course_991', self.checkpoints())

    def test_local_store_failure_rolls_back_entire_course(self):
        from sync import Store
        original = Store.ingest
        def fail(store, scope, family, *args, **kwargs):
            answer = original(store, scope, family, *args, **kwargs)
            if scope == 'course_992' and family == 'announcements':
                raise OSError('synthetic local storage failure')
            return answer
        with patch.object(Store, 'ingest', fail):
            self.failed(10)
        self.assertEqual(self.count('course_991'), 4)
        self.assertEqual(self.count('course_992'), 0)
        self.assertNotIn('course_992', self.checkpoints())

    def test_projection_failure_stops_and_never_advances_checkpoint(self):
        with patch('study_portal.build', side_effect=OSError('synthetic projection failure')):
            self.failed(6)
        self.assertNotIn('course_991', self.checkpoints())
        self.assert_validated_responses(6)

    def test_checkpoint_write_failure_stops_attempt(self):
        from sync_checkpoint import Checkpoint
        with patch.object(Checkpoint, 'complete_scope', side_effect=OSError('synthetic checkpoint failure')):
            self.failed(6)
        self.assertEqual(self.count('course_991'), 4)
        self.assertEqual(set(self.checkpoints()), set())
        self.assert_validated_responses(6)

    def test_final_receipt_write_failure_revokes_all_success_checkpoints(self):
        import rc2_multicourse as bridge
        original = bridge.atomic
        def fail(path, body):
            if Path(path).name == 'RC2_ATTEMPT.json' and json.loads(body).get('status') == 'complete_mock':
                raise OSError('synthetic final receipt failure')
            return original(path, body)
        with patch.object(bridge, 'atomic', fail):
            self.failed(20)
        self.assertEqual(set(self.checkpoints()), set())
        self.assert_validated_responses(20)

    def assert_validated_responses(self, count):
        import c1_preflight as g
        rows, state = self.ledger()
        self.assertEqual(state, 'failed')
        self.assertEqual(len(rows), count)
        for n, request, raw_receipt, status in rows:
            receipt = json.loads(raw_receipt)
            self.assertEqual(status, 'validated')
            self.assertEqual(receipt['outcome'], 'validated_response')
            self.assertNotIn('failure', receipt)
            self.assertEqual(g.digest((self.root / receipt['raw_path']).read_bytes()), receipt['response_sha256'])

    def test_independent_mock_transport_two_course_e2e_with_canvas_headers(self):
        def factory(responses):
            values = []
            for response in responses:
                if '/courses/99' in response.url:
                    base = response.url.replace('&page=2', '')
                    link = (f'<{response.url}>; rel="current", <{base}>; rel="first", '
                            f'<{base}&page=2>; rel="last"')
                    if response.link:
                        link += ', ' + response.link
                    response = replace(response, link=link)
                elif '/api/v1/courses?' in response.url:
                    response = replace(response, link=f'<{response.url}>; rel="current"')
                values.append(response)
            return IndependentMockTransport(values)
        self.session, self.http, self.root = fixture(self.outer, 'independent', transport_factory=factory)
        self.assertEqual(self.execute()['status'], 'complete_mock')
        self.assertEqual(len(self.http.calls), 20)
        self.assertEqual(self.count('course_991'), 4)
        self.assertEqual(self.count('course_992'), 4)
        self.assertEqual(set(self.checkpoints()), {'course_991', 'course_992'})
        rows, state = self.ledger()
        self.assertEqual(state, 'complete')
        self.assertTrue(all(r[3] == 'validated' for r in rows))
        self.assertEqual({r['course_id'] for r in self.http.calls if r['scope'] != 'account'}, {991, 992})
        from workbench_store import Store as Workbench
        tasks = Workbench(self.data).tasks()
        self.assertEqual({t['course'] for t in tasks}, {'TEST991', 'TEST992'})
        self.assertEqual(len(tasks), 4)
        self.assertTrue(all(t['test_data'] and not t['deadline_authoritative'] for t in tasks))
        self.assertFalse((self.data / 'SOURCE_GENERATION.json').exists())
        self.assertFalse((self.data / 'RUN_RESULT.json').exists())

    def test_transport_network_process_and_native_calls_denied_at_boundary(self):
        import ctypes
        actions = [lambda: socket.socket(), lambda: socket.getaddrinfo('canvas.example.invalid', 443),
                   lambda: subprocess.run([sys.executable, '-c', 'pass']),
                   lambda: os.system('true'), lambda: ctypes.CDLL(None)]
        for index, action in enumerate(actions):
            with self.subTest(action=index):
                class NetworkMock(IndependentMockTransport):
                    def send(adapter, request):
                        adapter.calls.append(dict(request))
                        action()
                        raise AssertionError('IO should be denied')
                self.session, self.http, _ = fixture(self.outer, 'io-' + str(index), root=self.root,
                                                     transport_factory=NetworkMock)
                result = self.failed(1)
                self.assertEqual(result['error'], 'mock_transport_io_denied')
                rows, _ = self.ledger()
                self.assertEqual(rows[0][3], 'failed')
                self.assertEqual(json.loads(rows[0][2])['outcome'], 'failed')
                self.assertEqual(set(self.checkpoints()), set())

    def test_independent_mock_cannot_relax_mock_only_plan_or_credentials(self):
        from c1_preflight import Rejected
        import c1_preflight as g
        from rc2_multicourse import MulticourseSession
        for index, changes in enumerate(({'decision': 'PRELIVE_APPROVED'}, {'max_gets': 21}, {})):
            with self.subTest(case=index):
                old, self.http, _ = fixture(self.outer, 'gate-' + str(index), root=self.root,
                                             transport_factory=IndependentMockTransport)
                old.plan_path.write_text(json.dumps(dict(old.plan, **changes)))
                binding = replace(old._binding, secret='KEYCHAIN') if index == 2 else old._binding
                self.session = MulticourseSession(old._auth, binding, self.http, old.plan_path,
                                                  g.digest(old.plan_path.read_bytes()))
                with self.assertRaises(Rejected):
                    self.session.admit()
                self.assertEqual(self.http.calls, [])

    def test_current_and_opaque_next_cannot_bypass_persistent_budget(self):
        self.session.admit()
        ledger = self.session._ledger
        for n in range(1, 21):
            ledger.execute('INSERT INTO requests VALUES(?,?,NULL,?)', (n, '{}', 'reserved'))
        ledger.commit()
        self.session._executing = True
        base = self.http.responses[2].url
        target = base + '&page=bookmark%3Abounded'
        link = f'<{base}>; rel="current", <{target}>; rel="next"'
        next_url = self.session._next(link, base, base, 1)
        with self.assertRaisesRegex(Exception, 'request_budget_exhausted'):
            self.session._request(next_url, 'course_991', 'assignments', 1, 2)
        self.assertEqual(self.http.calls, [])
        self.assertEqual(len(self.ledger()[0]), 20)
        ledger.close()
        self.session._ledger = None

    def test_transport_mode_and_send_replacement_rejected_before_dispatch(self):
        from c1_preflight import Rejected
        old = self.session
        class Live(IndependentMockTransport):
            mode = 'live'
        from rc2_multicourse import MulticourseSession
        with self.assertRaises(Rejected):
            MulticourseSession(old._auth, old._binding, Live(()), old.plan_path, old.plan_sha)
        self.session, self.http, _ = fixture(self.outer, 'replace-transport', root=self.root,
                                             transport_factory=IndependentMockTransport)
        self.session.admit()
        self.http.send = lambda request: self.fail('replaced send called')
        self.assertEqual(self.session.execute()['status'], 'failed')
        self.assertEqual(self.http.calls, [])

    def test_current_only_header_does_not_drive_or_consume_next_page(self):
        from rc2_multicourse import MulticourseSession
        self.change(2, link=f'<{self.http.responses[2].url}>; rel="current"')
        old = self.session
        self.http = IndependentMockTransport(self.http.responses)
        self.session = MulticourseSession(old._auth, old._binding, self.http, old.plan_path, old.plan_sha)
        self.session.admit()
        self.session._executing = True
        rows, _, receipts = self.session._list(991, 'assignments', 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(receipts), 1)
        self.assertEqual(len(self.http.calls), 1)
        self.session._ledger.close()
        self.session._ledger = None

    def test_opaque_next_cursor_forwarded_unchanged(self):
        for index in (2, 4, 6, 8, 12, 14, 16, 18):
            response = self.http.responses[index]
            base = response.url
            opaque = base + '&page=bookmark%3Aabc%2Fdef%3D'
            self.change(index, link=f'<{base}>; rel="current", <{opaque}>; rel="next"')
            self.change(index + 1, url=opaque, link=f'<{opaque}>; rel="current"')
        self.assertEqual(self.execute()['status'], 'complete_mock')
        self.assertEqual(len(self.http.calls), 20)
        self.assertTrue(all('page=bookmark%3Aabc%2Fdef%3D' in self.http.calls[i]['url']
                            for i in (3, 5, 7, 9, 13, 15, 17, 19)))

    def test_current_cannot_hide_duplicate_next_wrong_endpoint_or_bad_order(self):
        base = self.http.responses[2].url
        next_link = f'<{base}&page=2>; rel="next"'
        links = [next_link + ', ' + next_link,
                 f'<{ORIGIN}/api/v1/courses/991/discussion_topics?per_page=10&page=2>; rel="next"',
                 f'<{base}&page=1>; rel="next"', f'<{base}&page=3>; rel="next"',
                 f'<{base}&page=>; rel="next"']
        for index, link in enumerate(links):
            with self.subTest(link=link):
                if index:
                    self.session, self.http, _ = fixture(self.outer, 'current-invalid-' + str(index), root=self.root)
                self.change(2, link=f'<{base}>; rel="current", ' + link)
                self.failed(3)
                self.assertNotIn('course_991', self.checkpoints())

    def test_http_failure_marks_only_inflight_request_failed(self):
        self.change(5, status=503)
        self.failed(6)
        rows, _ = self.ledger()
        self.assertTrue(all(r[3] == 'validated' and json.loads(r[2])['outcome'] == 'validated_response'
                            for r in rows[:-1]))
        self.assertEqual(rows[-1][3], 'failed')
        self.assertEqual(json.loads(rows[-1][2])['outcome'], 'failed')
        self.assertEqual(set(self.checkpoints()), set())

    def test_live_mode_or_real_transport_rejected(self):
        from rc2_multicourse import MulticourseSession
        from c1_preflight import Rejected
        old = self.session
        with self.assertRaises(Rejected):
            MulticourseSession(old._auth, old._binding, object(), old.plan_path, old.plan_sha)
        self.session = MulticourseSession(replace(old._auth, mode='live'), old._binding,
                                         self.http, old.plan_path, old.plan_sha)
        with self.assertRaises(Rejected):
            self.session.admit()
        self.assertEqual(self.http.calls, [])

    def test_linked_worktree_requires_explicit_canonical_binding(self):
        from rc2_multicourse import MulticourseSession
        from c1_preflight import Rejected
        self.assertIsNotNone(self.session._auth.execution_identity)
        old = self.session
        plan = dict(old.plan, execution_identity=None)
        old.plan_path.write_text(json.dumps(plan))
        import c1_preflight as g
        self.session = MulticourseSession(replace(old._auth, execution_identity=None), old._binding,
                          self.http, old.plan_path, g.digest(old.plan_path.read_bytes()))
        with self.assertRaisesRegex(Rejected, 'canonical_identity_changed'):
            self.session._check()
        with self.assertRaises(Rejected):
            self.session.admit()
        self.assertEqual(self.http.calls, [])

    def test_canonical_head_binding_mismatch_zero_dispatch(self):
        from rc2_multicourse import MulticourseSession
        old = self.session
        binding = replace(old._auth.execution_identity, canonical_head='0' * 40)
        auth = replace(old._auth, execution_identity=binding)
        old.plan_path.write_text(json.dumps(dict(old.plan, execution_identity=asdict(binding))))
        import c1_preflight as g
        self.session = MulticourseSession(auth, old._binding, self.http, old.plan_path, g.digest(old.plan_path.read_bytes()))
        with self.assertRaisesRegex(g.Rejected, 'canonical_version_changed'):
            self.session._check()
        with self.assertRaises(Exception):
            self.session.admit()
        self.assertEqual(self.http.calls, [])

    def test_after_admission_plan_drift_zero_dispatch(self):
        self.session.admit()
        self.session.plan_path.write_text('{}')
        result = self.session.execute()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(self.http.calls, [])

    def test_after_admission_config_drift_zero_dispatch(self):
        self.session.admit()
        Path(self.session._auth.config).write_text('{}')
        result = self.session.execute()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(self.http.calls, [])

    def test_inherited_c1_request_cannot_bypass_ledger(self):
        self.session.admit()
        with self.assertRaisesRegex(Exception, 'bound_multicourse_plan_required'):
            self.session.request()
        self.assertEqual(self.http.calls, [])
        self.assertEqual(len(self.ledger()[0]), 0)
        with self.assertRaises(Exception):
            self.session.execute()

    def test_direct_unplanned_dispatch_rejected(self):
        self.session.admit()
        with self.assertRaises(Exception):
            self.session._request('https://evil.invalid/', 'account', 'profile', 1, 1)
        self.assertEqual(self.http.calls, [])
        self.session._ledger.close()

    def test_attempt_restart_rejected_after_completion(self):
        self.assertEqual(self.execute()['status'], 'complete_mock')
        second, http, _ = fixture(self.outer, root=self.root)
        with self.assertRaises(Exception):
            second.admit()
        self.assertEqual(http.calls, [])
        self.assertEqual(len(self.ledger()[0]), 20)

    def test_budget_cannot_be_reset_in_memory(self):
        self.session.admit()
        ledger = self.session._ledger
        for n in range(1, 21):
            ledger.execute('INSERT INTO requests VALUES(?,?,NULL,?)', (n, '{}', 'reserved'))
        ledger.commit()
        self.session._requests = 0
        result = self.session.execute()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['mock_gets'], 20)
        self.assertEqual(self.http.calls, [])

    def test_crash_and_process_restart_cannot_resume_or_refund(self):
        crash_root = self.outer / 'crash'
        crash_root.mkdir(mode=0o700)
        program = '''import sys,os
from pathlib import Path
sys.path[:0]=[sys.argv[1],sys.argv[2]]
from run_rc2_mock import fixture
from rc2_multicourse import SyntheticHTTP
original=SyntheticHTTP.send
def crash(http,request):
 if request['n']==8:os._exit(86)
 return original(http,request)
SyntheticHTTP.send=crash
s,h,r=fixture(Path(sys.argv[3]))
s.admit().execute()
'''
        result = subprocess.run([sys.executable, '-I', '-B', '-c', program, str(REPO / 'tools'), str(REPO / 'src'), str(crash_root)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 86, result.stderr)
        path = crash_root / 'control/rc2-attempt-mock-once.sqlite3'
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM requests').fetchone()[0], 8)
            self.assertEqual(db.execute('SELECT state FROM attempt').fetchone()[0], 'inflight')
        self.session, self.http, crash_private = fixture(crash_root)
        with self.assertRaises(Exception):
            self.session.admit()
        self.assertEqual(self.http.calls, [])
        status = json.loads((crash_private / 'data/OFFLINE_REPLAY.json').read_text())
        self.assertEqual(status['status'], 'failed')
        checkpoints = json.loads((crash_private / 'data/SYNC_CHECKPOINT.json').read_text())['scopes']
        self.assertNotIn('course_992', checkpoints)


if __name__ == '__main__':
    unittest.main(verbosity=2)
