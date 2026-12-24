"""RC2-P2a bounded execution bridge, synthetic transport ONLY.

Reuses C1 admission, C2-B durable reservation and RC2-P1 Store/version contracts.
There is deliberately no HTTP opener, credential reader or full Sync entry.
Trusted reviewer inputs are not a signature or an OS sandbox. Private roots
must have no hostile same-UID writer. Live admission remains unimplemented.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import datetime as dt
from platform_compat import lock_file
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from typing import Protocol
from urllib.parse import parse_qsl, urlsplit

import c1_preflight as g
import offline_replay as replay
import sync as canvas
import sync_checkpoint
from sync import Store, atomic, packed
from sync_checkpoint import Checkpoint

_LOADED_CODE = sys._getframe().f_code
_DEPENDENCIES = tuple((module, Path(module.__file__).absolute().read_bytes()
                               if (getattr(module, '__file__', None) and Path(module.__file__).is_file()) else b'')
                      for module in (replay, canvas, sync_checkpoint))
DISCOVERY = '/api/v1/courses?per_page=20'
FAMILIES = ('assignments', 'announcements')


def endpoint(course, family):
    suffix = 'assignments?per_page=10' if family == 'assignments' else 'discussion_topics?only_announcements=true&per_page=10'
    return f'/api/v1/courses/{course}/{suffix}'


def _validate_course_rows(rows, course, origin):
    netloc = urlsplit(origin).netloc
    for row in rows:
        g.require(str(row.get('course_id', '')) == str(course), 'course_identity_required')
        if row.get('html_url'):
            parsed = urlsplit(row['html_url'])
            g.require(parsed.scheme == 'https' and parsed.netloc == netloc
                      and parsed.username is None and parsed.password is None, 'source_origin_mismatch')


@dataclass(frozen=True)
class SyntheticResponse:
    url: str
    body: bytes
    observed_at: str
    principal: int
    status: int = 200
    link: str = ''


class MockTransport(Protocol):
    """Reviewed synchronous, synthetic-only adapter; no network fallback.

    Independent adapters implement this interface without inheriting our script
    runner. This is a trusted-code boundary, not a hostile-code OS sandbox.
    独立适配器仅用于受审查的合成测试；接口不构成恶意代码沙箱。
    """
    mode: str

    def send(self, request: dict) -> SyntheticResponse: ...


_MOCK_DISPATCH_DEPTH = 0


def _deny_mock_io(event, args):
    # Process-wide while any adapter runs, including its ordinary worker threads.
    # No subprocess/native escape via the supported Python APIs. Preopened raw
    # FDs/native code and hostile same-UID code remain outside this trust model.
    if _MOCK_DISPATCH_DEPTH and (event.startswith(('socket.', 'ctypes.', 'os.exec', 'os.spawn'))
            or event in ('subprocess.Popen', 'os.system', 'os.fork', 'os.forkpty', 'os.posix_spawn')):
        raise g.Rejected('mock_transport_io_denied')


sys.addaudithook(_deny_mock_io)


@contextmanager
def _mock_dispatch():
    global _MOCK_DISPATCH_DEPTH
    _MOCK_DISPATCH_DEPTH += 1
    try:
        yield
    finally:
        _MOCK_DISPATCH_DEPTH -= 1


def _transport_identity(transport):
    with _mock_dispatch():
        send = getattr(transport, 'send', None)
        g.require(getattr(transport, 'mode', None) == 'synthetic'
                  and callable(send) and getattr(send, '__self__', None) is transport
                  and getattr(send, '__func__', None) is not None, 'live_transport_suspended')
        return (type(transport), send.__func__, transport.mode)


class SyntheticHTTP:
    """Finite in-memory script, no fallback or network capability."""
    mode = 'synthetic'

    def __init__(self, responses):
        g.require(type(responses) is tuple, 'synthetic_script_required')
        self.responses = responses
        self.calls = []

    def send(self, request):
        self.calls.append(dict(request))
        g.require(len(self.calls) <= len(self.responses), 'synthetic_script_exhausted')
        value = self.responses[len(self.calls) - 1]
        if isinstance(value, BaseException):
            raise value
        g.require(type(value) is SyntheticResponse, 'synthetic_response_required')
        return value


class MulticourseSession(g.Session):
    def __init__(self, authorization, binding, transport: MockTransport, plan_path, plan_sha256):
        super().__init__(authorization, binding, g.MockHTTP())
        _transport_identity(transport)
        self.http = transport
        self.plan_path = Path(plan_path)
        self.plan_sha = plan_sha256
        self.plan = json.loads(g.regular_bytes(self.plan_path))
        self.root = Path(authorization.isolated_root)
        self.data = self.root / 'data'
        self._root_identity = g.directory(self.root, private=True)
        self._rc_config_sha = g.digest(g.regular_bytes(self.root / 'config.json'))
        self._ledger = None
        self._last_observed = None
        self._executing = False
        self._inflight_request = None
        self._seal = (authorization, binding, transport, _transport_identity(transport),
                      MulticourseSession.execute, MulticourseSession._request,
                      self.plan_path, plan_sha256, packed(self.plan))

    def _target_check(self, target):
        g.require(g.directory(target, private=True) == self._root_identity, 'isolation_changed')
        replay._validate_root(target)
        g.require(g.digest(g.regular_bytes(target / 'config.json')) == self._rc_config_sha,
                  'private_config_changed')
        cfg = json.loads(g.regular_bytes(target / 'config.json'))
        g.require(cfg['canvas_url'] == self._auth.instance and cfg.get('synthetic_only') is True,
                  'synthetic_root_required')
        # Pure path checks, without opening installed configuration or databases.
        g.require('/Library/Application Support/' not in str(target)
                  and 'CampusKeep-Study' not in str(target), 'formal_root_denied')

    def _policy_check(self):
        a, p = self._auth, self.plan
        g.require(a.mode == 'offline' and a.method == 'GET' and not a.formal_writes
                  and a.endpoints == (g.PROFILE, DISCOVERY), 'live_execution_suspended')
        g.require(self._seal == (a, self._binding, self.http, _transport_identity(self.http),
                  MulticourseSession.execute, MulticourseSession._request,
                  self.plan_path, self.plan_sha, packed(p)), 'execution_replaced')
        g.require(g.digest(g.regular_bytes(self.plan_path)) == self.plan_sha, 'plan_changed')
        expected = {'decision': 'MOCK_ONLY', 'repo': a.repo, 'head': a.head,
                    'manifest_sha256': a.manifest_sha256, 'config_sha256': a.config_sha256,
                    'attempt_id': a.attempt_id, 'private_parent': a.isolated_parent,
                    'execution_identity': asdict(a.execution_identity) if a.execution_identity else None,
                    'private_root': a.isolated_root, 'origin': a.instance,
                    'rc_config_sha256': self._rc_config_sha,
                    'max_gets': 20, 'profile_gets': 2, 'discovery_gets': 2,
                    'rounds': 2, 'max_pages': 2, 'retries': 0, 'redirects': 0, 'downloads': 0}
        g.require(all(p.get(k) == v and type(p.get(k)) is type(v) for k, v in expected.items()),
                  'plan_binding_invalid')
        g.require(type(p.get('principal')) is int and p['principal'] > 0
                  and type(p.get('courses')) is list and len(p['courses']) == 2
                  and len(set(p['courses'])) == 2
                  and all(type(c) is int and c > 0 for c in p['courses']), 'plan_scope_invalid')
        # This revision cannot even target a real Canvas origin.
        g.require(urlsplit(a.instance).hostname.endswith('.invalid'), 'synthetic_origin_required')
        path = Path(__file__).absolute()
        g.require(path == Path(a.repo) / 'src/rc2_multicourse.py'
                  and compile(g.regular_bytes(path), str(path), 'exec', dont_inherit=True,
                              optimize=sys.flags.optimize) == _LOADED_CODE, 'loaded_bridge_changed')
        for module, raw in _DEPENDENCIES:
            path = Path(module.__file__).absolute()
            g.require(path == Path(a.repo) / 'src' / path.name and g.regular_bytes(path) == raw,
                      'loaded_dependency_changed')

    def admit(self):
        super().admit()  # C1 O_EXCL reservation makes every admission one-shot.
        self._state = 'failed'
        path = Path(self._auth.isolated_parent) / ('rc2-attempt-' + self._auth.attempt_id + '.sqlite3')
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        self._ledger = sqlite3.connect(path)
        self._ledger.execute('PRAGMA synchronous=FULL')
        self._ledger.executescript('''
            CREATE TABLE attempt(plan_sha TEXT, pid INTEGER, state TEXT);
            CREATE TABLE requests(n INTEGER PRIMARY KEY, request TEXT, receipt TEXT, state TEXT);
        ''')
        self._ledger.execute('INSERT INTO attempt VALUES(?,?,?)', (self.plan_sha, os.getpid(), 'ready'))
        self._ledger.commit()
        self._state = 'ready'
        return self

    def _next(self, link, current, base, page):
        if not link:
            return None
        # Strict Link grammar; unknown/malformed/ambiguous values fail closed.
        matches = []
        for part in link.split(','):
            match = re.fullmatch(r'\s*<([^<>\s]+)>;\s*rel="(next|prev|first|last|current)"\s*', part)
            g.require(match is not None, 'pagination_link_invalid')
            url, relation = match.groups()
            parsed, initial = urlsplit(url), urlsplit(base)
            pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
            g.require(parsed.scheme == 'https' and parsed.netloc == initial.netloc
                      and not parsed.username and not parsed.password and not parsed.fragment
                      and parsed.path == initial.path and '\\' not in url and '%' not in parsed.path,
                      'pagination_origin_or_endpoint')
            query = dict(pairs)
            original = dict(parse_qsl(initial.query, strict_parsing=True))
            g.require(len(query) == len(pairs)
                      and set(original) <= set(query) <= set(original) | {'page'}
                      and all(query[k] == v for k, v in original.items()), 'pagination_query_invalid')
            if relation == 'next':
                cursor = query.get('page', '')
                g.require(cursor and len(cursor) <= 512 and not any(c.isspace() or ord(c) < 32 for c in cursor),
                          'pagination_query_invalid')
                # Numeric pages retain strict progression. Canvas opaque page
                # cursors are forwarded byte-for-byte, never synthesized.
                current_cursor = dict(parse_qsl(urlsplit(current).query)).get('page', '1')
                g.require(url != current and cursor != current_cursor
                          and (not cursor.isdecimal() or cursor == str(page + 1)),
                          'pagination_order_invalid')
                matches.append(url)
        g.require(len(matches) <= 1, 'pagination_ambiguous')
        g.require(not matches or page < 2, 'pagination_limit_incomplete')
        return matches[0] if matches else None

    def _request(self, url, scope, family, round_number, page):
        g.require(self._state == 'ready' and self._executing, 'attempt_terminal')
        self._state = 'failed'
        g.require(self._check() == self._snapshot, 'authorization_state_changed')
        g.require(type(round_number) is int and round_number in (1, 2)
                  and type(page) is int and page in (1, 2), 'request_plan_invalid')
        if scope == 'account':
            g.require(family in ('profile', 'discovery') and page == 1, 'request_scope_rejected')
            expected = self._auth.instance + (g.PROFILE if family == 'profile' else DISCOVERY)
            g.require(url == expected, 'request_url_rejected')
        else:
            g.require(scope in {f'course_{c}' for c in self.plan['courses']} and family in FAMILIES,
                      'request_scope_rejected')
            expected = self._auth.instance + endpoint(int(scope[7:]), family)
            if page == 1:
                g.require(url == expected, 'request_url_rejected')
            else:
                # Reapply the same HTTPS, exact endpoint and bounded-query gate
                # at the dispatch boundary, even for internally supplied URLs.
                self._next(f'<{url}>; rel="next"', expected, expected, 1)
        ledger = self._ledger
        ledger.execute('BEGIN IMMEDIATE')
        try:
            g.require(ledger.execute('SELECT * FROM attempt').fetchone() ==
                      (self.plan_sha, os.getpid(), 'ready'), 'attempt_terminal')
            used = ledger.execute('SELECT count(*) FROM requests').fetchone()[0]
            g.require(used < 20, 'request_budget_exhausted')
            bucket = ledger.execute('SELECT request FROM requests').fetchall()
            same = [json.loads(r[0]) for r in bucket if json.loads(r[0])['family'] == family
                    and json.loads(r[0])['scope'] == scope]
            g.require(len(same) < (2 if family in ('profile', 'discovery') else 4), 'scope_budget_exhausted')
            request = {'n': used + 1, 'attempt': self._auth.attempt_id, 'round': round_number,
                       'method': 'GET', 'url': url, 'scope': scope, 'family': family,
                       'page': page, 'expected_principal': self.plan['principal'],
                       'mode': 'synthetic', 'course_id': None if scope == 'account' else int(scope[7:])}
            ledger.execute('INSERT INTO requests VALUES(?,?,NULL,?)', (used + 1, packed(request), 'reserved'))
            ledger.execute('UPDATE attempt SET state="inflight"')
            ledger.commit()  # Count failures/crashes before dispatch; never refund.
        except BaseException:
            ledger.rollback()
            raise
        self._inflight_request = used + 1
        self._requests = used + 1
        with _mock_dispatch():
            response = self.http.send(dict(request))
        g.require(type(response) is SyntheticResponse, 'synthetic_response_required')
        receipt = dict(request, response_url=response.url, response_status=response.status,
                       response_sha256=g.digest(response.body), observed_at=response.observed_at,
                       response_principal=response.principal, link=response.link,
                       response_id=f'{self._auth.attempt_id}/{used + 1}', outcome='received')
        ledger.execute('UPDATE requests SET receipt=?,state="received" WHERE n=?', (packed(receipt), used + 1))
        ledger.commit()
        g.require(response.status == 200 and response.url == url and type(response.principal) is int
                  and response.principal == self.plan['principal'], 'response_identity_or_status')
        observed = replay._instant(response.observed_at)
        g.require(observed is not None and (self._last_observed is None or observed >= self._last_observed),
                  'observation_time_invalid')
        g.require(type(response.body) is bytes and len(response.body) <= 4 * 1024 * 1024, 'response_too_large')
        value = json.loads(response.body)
        self._last_observed = observed
        # Persist exact synthetic wire bytes separately from Store's cleaned raw snapshot.
        raw_path = self.root / 'capture' / f'{self._auth.attempt_id}-{used + 1:02d}.json'
        atomic(raw_path, response.body.decode('utf-8'))
        receipt['raw_path'] = str(raw_path.relative_to(self.root))
        receipt['outcome'] = 'validated_response'
        ledger.execute('UPDATE requests SET receipt=?,state="validated" WHERE n=?', (packed(receipt), used + 1))
        ledger.execute('UPDATE attempt SET state="ready"')
        ledger.commit()
        self._inflight_request = None
        self._state = 'ready'
        return value, response, receipt

    def request(self, *args, **kwargs):
        # Do not expose C1's independent one-profile mock route on this attempt.
        self._state = 'failed'
        if self._ledger is not None:
            self._ledger.execute('UPDATE attempt SET state="failed"')
            self._ledger.commit()
            self._ledger.close()
            self._ledger = None
        raise g.Rejected('bound_multicourse_plan_required')

    def _list(self, course, family, round_number):
        base = self._auth.instance + endpoint(course, family)
        url, rows, receipts = base, [], []
        for page in (1, 2):
            value, response, receipt = self._request(url, f'course_{course}', family, round_number, page)
            g.require(type(value) is list, 'list_payload_required')
            rows.extend(value)
            replay._validate_payload({'scope': f'course_{course}', 'family': family}, rows)
            _validate_course_rows(value, course, self._auth.instance)
            receipts.append(receipt)
            url = self._next(response.link, url, base, page)
            if url is None:
                for item in receipts:
                    item['pagination_complete'] = True
                return rows, response.observed_at, receipts
        raise g.Rejected('pagination_limit_incomplete')

    def _apply_course(self, store, checkpoint, course, metadata, discovery, round_number):
        scope = f'course_{course}'
        entries, all_receipts = [], []
        for family in FAMILIES:
            payload, observed, receipts = self._list(course, family, round_number)
            all_receipts.extend(receipts)
            path = self.root / 'capture' / f'{self._auth.attempt_id}-r{round_number}-{course}-{family}.json'
            atomic(path, packed(payload))
            entries.append({'scope': scope, 'family': family, 'path': path,
                            'observed_at': observed, 'complete': True})
        course_path = self.root / 'capture' / f'{self._auth.attempt_id}-r{round_number}-{course}-course.json'
        atomic(course_path, packed(metadata))
        entries.append({'scope': 'account', 'family': 'known_courses', 'path': course_path,
                        'observed_at': discovery['observed_at'], 'complete': False})
        run_id = f'rc2-mock-{self._auth.attempt_id}-r{round_number}-{course}'
        rounds = [{'run_id': run_id, 'endpoints': entries}]
        prepared, rejected = replay._prepare(store, self.root, rounds, set())
        g.require(not rejected, 'source_version_rejected')
        dispositions = []
        store.db.execute('BEGIN IMMEDIATE')
        try:
            for ei, entry in enumerate(entries):
                payload, key, head, identity = prepared[(0, ei)]
                dispositions.append(replay._apply_version(store, entry, payload, key, head, identity))
            g.require('superseded' not in dispositions, 'source_version_superseded')
            store.db.execute('INSERT INTO rc2_source_evidence VALUES(?,?,?)',
                             (run_id, scope, packed([discovery, *all_receipts])))
            store.db.commit()
        except BaseException:
            store.db.rollback()
            raise
        # A projection failure must stop the attempt before any success checkpoint.
        from study_portal import build
        projection = build(self.data)
        g.require(not any(d.get('index_error') for d in projection.get('decks', [])), 'projection_failed')
        if 'superseded' not in dispositions:
            checkpoint.complete_scope(scope, {'source': 'RC2_SYNTHETIC', 'run_id': run_id,
                                             'plan_sha256': self.plan_sha}, [])
        return {'course_id': course, 'round': round_number, 'dispositions': dispositions,
                'observed_at': entries[0]['observed_at']}

    def execute(self):
        with self._lock:
            g.require(self._state == 'ready' and not self._executing, 'attempt_terminal')
            self._executing = True
        result = {'mode': 'synthetic', 'status': 'failed', 'online_success': False,
                  'canvas_requests': 0, 'mock_gets': 0, 'courses': [], 'error': None,
                  'account_coverage': False, 'plan_sha256': self.plan_sha}
        store, checkpoint, active_scope = None, None, None
        lock_fd = os.open(self.data / 'OFFLINE_REPLAY.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        lock_file(lock_fd, exclusive=True, nonblocking=False)
        previous_config = os.environ.get('CAMPUSKEEP_CONFIG')
        try:
            g.require(self._check() == self._snapshot, 'authorization_state_changed')
            atomic(self.data / 'OFFLINE_REPLAY.json', packed(dict(result, mode='offline_replay',
                   label='合成多课程门禁 / Synthetic multicourse gate', status='failed',
                   note='尝试未完成；保留历史数据。 / Attempt not completed; historical data retained.')))
            atomic(self.data / 'RC2_ATTEMPT.json', packed(dict(result, status='running')))
            os.environ['CAMPUSKEEP_CONFIG'] = str(self.root / 'config.json')
            store = Store(self.data)
            replay._version_tables(store.db)
            store.db.execute('CREATE TABLE IF NOT EXISTS rc2_source_evidence(run TEXT,scope TEXT,body TEXT,PRIMARY KEY(run,scope))')
            store.db.commit()
            checkpoint = Checkpoint(self.data, 'rc2-mock-' + self._auth.attempt_id)
            # Revoke both planned scopes before any request can fail or crash.
            for course in self.plan['courses']:
                checkpoint.invalidate(f'course_{course}')
            checkpoint.invalidate('account')
            for round_number in (1, 2):
                active_scope = 'account'
                profile, response, _ = self._request(self._auth.instance + g.PROFILE, 'account', 'profile', round_number, 1)
                g.require(type(profile) is dict and type(profile.get('id')) is int
                          and profile['id'] == self.plan['principal'] and not response.link, 'principal_changed')
                courses, response, discovery = self._request(self._auth.instance + DISCOVERY, 'account', 'discovery', round_number, 1)
                g.require(type(courses) is list and all(type(c) is dict and type(c.get('id')) is int for c in courses),
                          'discovery_shape')
                g.require(len({c['id'] for c in courses}) == len(courses), 'duplicate_course_identity')
                # Discovery is one bounded sample per round; never account coverage.
                discovery_next = self._next(response.link, response.url, self._auth.instance + DISCOVERY, 1)
                selected = {c['id']: c for c in courses if c['id'] in self.plan['courses']}
                g.require(set(selected) == set(self.plan['courses']), 'authorized_course_not_confirmed')
                discovery['pagination_complete'] = discovery_next is None
                discovery['account_coverage'] = False
                for course in self.plan['courses']:
                    active_scope = f'course_{course}'
                    checkpoint.invalidate(active_scope)
                    metadata = dict(selected[course], test_data=True)
                    result['courses'].append(self._apply_course(store, checkpoint, course, metadata, discovery, round_number))
            active_scope = 'account'  # Final publication affects the whole attempt.
            checkpoint.finish()
            result['status'] = 'complete_mock'
            self._publish_status(result)
            self._ledger.execute('UPDATE attempt SET state="complete"')
            self._ledger.commit()
            self._state = 'complete'
        except BaseException as error:
            self._state = 'failed'
            result['status'] = 'failed'
            result['error'] = str(error) if isinstance(error, (g.Rejected, replay.ReplayError)) else type(error).__name__
            if self._ledger is not None:
                last = self._ledger.execute('SELECT n,receipt,state FROM requests WHERE n=?',
                                            (self._inflight_request,)).fetchone()
                # Only an unfinished HTTP dispatch can fail its request row.
                # Parsing/domain/projection/checkpoint failures belong to the
                # attempt and must preserve already validated response evidence.
                if last is not None and last[2] in ('reserved', 'received'):
                    receipt = json.loads(last[1]) if last[1] else {}
                    receipt.update(outcome='failed', failure=result['error'])
                    self._ledger.execute('UPDATE requests SET state="failed",receipt=? WHERE n=?', (packed(receipt), last[0]))
                self._ledger.execute('UPDATE attempt SET state="failed"')
                self._ledger.commit()
            if checkpoint is not None:
                # Account identity/discovery failure invalidates all bound scopes.
                affected = self.plan['courses'] if active_scope in (None, 'account') else [int(active_scope[7:])]
                for course in affected:
                    checkpoint.invalidate(f'course_{course}')
            if store is not None and active_scope and active_scope != 'account':
                for family in FAMILIES:
                    store.endpoint(active_scope, family, 'failed', dt.datetime.now(dt.timezone.utc).isoformat())
            try:
                self._publish_status(result)
            except Exception:
                # A broken filesystem cannot receive a new status; the durable
                # admission reservation still prevents restart or more requests.
                result['status_publication'] = 'failed'
        finally:
            if previous_config is None:
                os.environ.pop('CAMPUSKEEP_CONFIG', None)
            else:
                os.environ['CAMPUSKEEP_CONFIG'] = previous_config
            os.close(lock_fd)
            if store is not None:
                store.db.close()
            result['mock_gets'] = self._requests
            self._state = 'complete' if result['status'] == 'complete_mock' else 'failed'
            if self._ledger is not None:
                result['mock_gets'] = self._ledger.execute('SELECT count(*) FROM requests').fetchone()[0]
                self._ledger.close()
                self._ledger = None
        return result

    def _publish_status(self, result):
        result['mock_gets'] = self._ledger.execute('SELECT count(*) FROM requests').fetchone()[0]
        # Existing UI explicitly labels this as offline; no online generation receipts.
        ui = dict(result, status='applied' if result['status'] == 'complete_mock' else 'failed',
                  mode='offline_replay', label='合成多课程门禁 / Synthetic multicourse gate',
                  ingestion_status=result['status'], projection_status='applied' if result['status'] == 'complete_mock' else 'unconfirmed',
                  note='合成测试；不是在线同步。 / Synthetic test, not an online sync.',
                  applied_at=dt.datetime.now(dt.timezone.utc).isoformat())
        atomic(self.data / 'OFFLINE_REPLAY.json', packed(ui))
        atomic(self.data / 'RC2_ATTEMPT.json', packed(result))


# The live variant keeps C1's admission, credential reader and actual request
# dispatch. P2a's endpoint grammar and same-origin two-page parser are reused.
from c1_live import LiveSession
import signal
import time


class LiveMulticourseSession(LiveSession):
    """One explicit two-course attempt; discovery pauses before course reads."""
    def __init__(self, authorization, binding, plan_path, plan_sha256):
        super().__init__(authorization, binding, budget=20)
        self.plan_path = Path(plan_path)
        self.plan_sha = plan_sha256
        self.plan = json.loads(g.regular_bytes(self.plan_path))
        self._phase = 'start'
        self._context = None
        self._wire_keys = set()
        self._discovered = {}
        self.confirmed = ()
        self.principal = None
        self.receipts = []
        self.discovery_observed = {}
        self.ledger = None
        self.discovery_complete = False
        self.round_changes = []

    def _policy_check(self):
        super()._policy_check()
        a, p = self._auth, self.plan
        rounds = p.get('rounds')
        g.require(type(rounds) is int and rounds in (1, 2), 'round_scope_invalid')
        parsed_origin = urlsplit(a.instance)
        g.require(parsed_origin.scheme == 'https' and bool(parsed_origin.hostname), 'live_origin_invalid')
        expected = {'decision': 'USER_APPROVED_ONCE', 'repo': a.repo, 'head': a.head,
                    'origin': a.instance, 'attempt_id': a.attempt_id,
                    'manifest_sha256': a.manifest_sha256, 'config_sha256': a.config_sha256,
                    'max_gets': 20, 'profile_gets': 2, 'discovery_gets': 2,
                    'course_gets': 8 * rounds, 'rounds': rounds, 'courses_required': 2,
                    'max_pages': 2, 'request_timeout': 10, 'attempt_seconds': 600,
                    'max_response_bytes': 4 * 1024 * 1024,
                    'retries': 0, 'redirects': 0, 'downloads': 0}
        g.require(a.instance == expected['origin']
                  and all(p.get(k) == v and type(p.get(k)) is type(v) for k, v in expected.items()),
                  'live_plan_invalid')
        g.require(g.digest(g.regular_bytes(self.plan_path)) == self.plan_sha, 'plan_changed')
        cfg = Path(p['product_root']) / 'config.json'
        g.require(g.digest(g.regular_bytes(cfg)) == p['product_config_sha256'], 'product_config_changed')
        config = json.loads(g.regular_bytes(cfg))
        g.require(config.get('canvas_url') == a.instance and config.get('rc2_desktop') is True
                  and config['data_root'] == str(cfg.parent / 'data')
                  and cfg.parent.parent == Path(a.isolated_parent), 'product_target_invalid')
        path = Path(__file__).absolute()
        g.require(path == Path(a.repo) / 'src/rc2_multicourse.py'
                  and compile(g.regular_bytes(path), str(path), 'exec', dont_inherit=True,
                              optimize=sys.flags.optimize) == _LOADED_CODE, 'loaded_bridge_changed')

    def admit(self):
        super().admit()
        self.ledger = sqlite3.connect(Path(self._auth.isolated_parent) / 'requests.sqlite3')
        self.ledger.execute('PRAGMA synchronous=FULL')
        self.ledger.execute('CREATE TABLE requests(n INTEGER PRIMARY KEY, bucket TEXT, endpoint TEXT, receipt TEXT)')
        self.ledger.commit()
        return self

    def _scope(self, endpoint):
        if self._context is None or endpoint != self._context[1]:
            return False
        bucket = self._context[0]
        if bucket == 'profile_start':
            return self._phase == 'start' and self._requests == 0 and endpoint == g.PROFILE
        if bucket == 'profile_end':
            return self._phase == 'collecting' and endpoint == g.PROFILE
        if bucket == 'discovery':
            if self._phase != 'discovering':
                return False
            base = DISCOVERY
        else:
            if not (self._phase == 'collecting' and len(self.confirmed) == 2
                    and any(bucket == f'r{r}/{c}/{f}' for r in range(1, self.plan['rounds'] + 1) for c in self.confirmed for f in FAMILIES)):
                return False
            _, cid, family = bucket.split('/')
            base = globals()['endpoint'](int(cid), family)
        if endpoint != base:
            original = self._auth.instance + base
            MulticourseSession._next(self, f'<{self._auth.instance + endpoint}>; rel="next"', original, original, 1)
        return True

    def _endpoint_fresh(self, endpoint):
        return (self._context[0], endpoint) not in self._wire_keys

    def _reserve_wire(self):
        bucket, endpoint = self._context
        if bucket.startswith('profile_'):
            count = self.ledger.execute("SELECT count(*) FROM requests WHERE bucket LIKE 'profile_%'").fetchone()[0]
            g.require(count < 2, 'profile_budget')
        elif bucket == 'discovery':
            count = self.ledger.execute("SELECT count(*) FROM requests WHERE bucket='discovery'").fetchone()[0]
            g.require(count < 2, 'discovery_budget')
        else:
            count = self.ledger.execute('SELECT count(*) FROM requests WHERE bucket=?', (bucket,)).fetchone()[0]
            total = self.ledger.execute("SELECT count(*) FROM requests WHERE bucket LIKE 'r%'").fetchone()[0]
            g.require(count < 2 and total < self.plan['course_gets'], 'course_budget')
        self.ledger.execute('INSERT INTO requests VALUES(?,?,?,NULL)', (self._requests, bucket, endpoint))
        self.ledger.commit()  # Failed dispatches count; no refund or resume.
        self._wire_keys.add((bucket, endpoint))

    def request(self, *args, **kwargs):
        raise g.Rejected('bound_multicourse_sequence_required')

    def _get(self, endpoint, bucket):
        g.require(self._state == 'ready' and time.monotonic() < self._auth.expires_monotonic, 'attempt_terminal_or_expired')
        self._context = (bucket, endpoint)
        previous = signal.getsignal(signal.SIGALRM)
        def timeout(signum, frame):
            raise TimeoutError('bounded_request_timeout')
        signal.signal(signal.SIGALRM, timeout)
        signal.setitimer(signal.ITIMER_REAL, min(10, self._auth.expires_monotonic - time.monotonic()))
        try:
            result = super().request(endpoint)
            receipt = dict(result['wire'], request_url=self._auth.instance + endpoint,
                           method='GET', request_number=self._requests, bucket=bucket,
                           raw_file=f'response-{self._requests:02d}.json')
            self.receipts.append(receipt)
            self.ledger.execute('UPDATE requests SET receipt=? WHERE n=?', (packed(receipt), self._requests))
            self.ledger.commit()
            return result
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
            self._context = None

    def _pages(self, endpoint, bucket):
        base = self._auth.instance + endpoint
        url, rows, receipts = base, [], []
        for page in (1, 2):
            result = self._get(url.removeprefix(self._auth.instance), bucket)
            g.require(type(result['data']) is list, 'list_payload_required')
            rows.extend(result['data'])
            receipts.append(self.receipts[-1])
            next_url = MulticourseSession._next(self, result['wire']['link'], url, base, page)
            if next_url is None:
                return rows, result['wire']['observed_at'], receipts
            url = next_url
        raise g.Rejected('pagination_limit_incomplete')

    def discover(self):
        result = self._get(g.PROFILE, 'profile_start')
        profile = result['data']
        g.require(type(profile) is dict and type(profile.get('id')) is int and profile['id'] > 0,
                  'profile_identity_invalid')
        self.principal = profile['id']
        self._phase = 'discovering'
        courses, observed, receipts = self._pages(DISCOVERY, 'discovery')
        g.require(all(type(c) is dict and type(c.get('id')) is int and c['id'] > 0 for c in courses)
                  and len({c['id'] for c in courses}) == len(courses), 'discovery_identity_invalid')
        self._discovered = {c['id']: c for c in courses}
        self.discovery_observed = {c['id']: observed for c in courses}
        self.discovery_complete = True
        self._phase = 'awaiting_confirmation'
        return [{k: c.get(k) for k in ('id', 'name', 'course_code', 'term') if c.get(k) is not None}
                for c in courses]

    def confirm(self, courses):
        g.require(self._phase == 'awaiting_confirmation' and time.monotonic() < self._auth.expires_monotonic,
                  'confirmation_expired')
        g.require(type(courses) is list and len(courses) == 2 and len(set(courses)) == 2
                  and all(type(c) is int and c in self._discovered for c in courses), 'course_confirmation_invalid')
        g.require(self._check() == self._snapshot, 'authorization_state_changed')
        self.confirmed = tuple(courses)
        self._phase = 'collecting'
        return self.confirmed

    def collect(self, desktop):
        g.require(self._phase == 'collecting' and len(self.confirmed) == 2, 'course_confirmation_required')
        from sync_checkpoint import Checkpoint
        existing = Store(desktop.wb.root)
        existing.db.close()
        # Existing checkpoint scopes are revoked before any new collection.
        checkpoint = Checkpoint(desktop.wb.root, 'rc2-live-' + self._auth.attempt_id)
        for cid in self.confirmed:
            checkpoint.invalidate('course_' + str(cid))
        rounds = []
        for round_number in range(1, self.plan['rounds'] + 1):
            batches, observations = [], {}
            for cid in self.confirmed:
                metadata = dict(self._discovered[cid], test_data=False)
                metadata['enrollments'] = metadata.get('enrollments') or []
                batch = {'course': metadata}
                observations[(cid, 'known_courses')] = self.discovery_observed[cid]
                for family in FAMILIES:
                    rows, observed, receipts = self._pages(endpoint(cid, family), f'r{round_number}/{cid}/{family}')
                    replay._validate_payload({'scope': 'course_' + str(cid), 'family': family}, rows)
                    _validate_course_rows(rows, cid, self._auth.instance)
                    batch[family] = rows
                    observations[(cid, family)] = observed
                batches.append(batch)
            rounds.append((batches, observations))
        post = self._get(g.PROFILE, 'profile_end')
        g.require(type(post['data']) is dict and post['data'].get('id') == self.principal, 'principal_changed')
        # Publish only after the final profile proves the same account.
        for number, (batches, observations) in enumerate(rounds, 1):
            with sqlite3.connect(desktop.wb.root / 'history.sqlite3') as db:
                before = db.execute('SELECT count(*) FROM changes').fetchone()[0]
            desktop.apply_batches(batches, f'rc2-live-{self._auth.attempt_id}-r{number}', 'live',
                observations=observations, complete=True,
                provenance={'authenticated_profile_id': self.principal,
                            'profile_start': self.receipts[0], 'profile_end': self.receipts[-1],
                            'requests': self.receipts, 'confirmed_courses': list(self.confirmed)})
            with sqlite3.connect(desktop.wb.root / 'history.sqlite3') as db:
                after = db.execute('SELECT count(*) FROM changes').fetchone()[0]
            self.round_changes.append(after - before)
        for cid in self.confirmed:
            checkpoint.complete_scope('course_' + str(cid), {'source': 'RC2_LIVE', 'attempt': self._auth.attempt_id}, [])
        g.require(time.monotonic() < self._auth.expires_monotonic, 'attempt_expired')
        checkpoint.finish()
        self._phase = self._state = 'complete'
        return {'courses': len(self.confirmed),
                'assignments': sum(len(b['assignments']) for b in rounds[-1][0]),
                'announcements': sum(len(b['announcements']) for b in rounds[-1][0]),
                'requests': self._requests, 'round_changes': self.round_changes,
                'pagination_complete': True, 'account_verified': True}

    def close(self):
        self._state = 'complete' if self._state == 'complete' else 'failed'
        if self._api is not None:
            self._api.token = ''
        self._api = None
        self._api_identity = None
        if self.ledger is not None:
            self.ledger.close()
