"""Secret-free assignment request receipts and offline integrity checks.

VERIFIED here means a local evidence binding, never effective-date authority.
"""
from contextlib import closing
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def sha(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


def origin(value):
    try:
        u = urlsplit(value)
        if u.scheme != 'https' or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('', '/'):
            return None
        port = u.port
        host = u.hostname.lower()
        if ':' in host:
            host = '[' + host + ']'
        return 'https://' + host + (':' + str(port) if port not in (None, 443) else '')
    except (ValueError, TypeError, AttributeError):
        return None


def instant(value):
    try:
        t = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return t if t.tzinfo is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def due_state(body):
    if 'due_at' not in body:
        return 'MISSING'
    if body['due_at'] is None:
        return 'PRESENT_NULL'
    return 'PRESENT_VALID_TZ' if instant(body['due_at']) else 'INVALID'


def numeric_id(value):
    return str(value) if type(value) in (int, str) and re.fullmatch(r'[1-9][0-9]*', str(value)) else None


def page_metadata(url):
    """Only numeric endpoint IDs and enumerated date-relevant query values.

    Never retain arbitrary names/values, cursor URLs, headers or client data.
    """
    try:
        u = urlsplit(url)
        source = origin(u.scheme + '://' + u.netloc)
        if not source or u.fragment or not re.fullmatch(r'/api/v1/(?:courses/[1-9][0-9]*/assignments(?:/[1-9][0-9]*)?|users/self/(?:profile|enrollments))', u.path):
            return None
        query = parse_qs(u.query, keep_blank_values=True)
        params = {}
        complete = not (set(query) - {'include[]', 'per_page', 'override_assignment_dates', 'all_dates', 'page', 'cursor', 'state[]'})
        for key in ('override_assignment_dates', 'all_dates'):
            if key in query:
                if len(query[key]) == 1 and query[key][0].lower() in ('true', 'false'):
                    params[key] = query[key][0].lower()
                else:
                    complete = False
        if 'include[]' in query:
            allowed = {'submission', 'assignment_visibility', 'overrides', 'all_dates'}
            params['include[]'] = sorted(set(v for v in query['include[]'] if v in allowed))
            complete = complete and all(v in allowed for v in query['include[]'])
        if 'per_page' in query:
            if query['per_page'] == ['100']:
                params['per_page'] = 100
            else:
                complete = False
        if 'state[]' in query:
            complete = complete and u.path == '/api/v1/users/self/enrollments'
            allowed = {'active', 'invited', 'creation_pending', 'completed', 'inactive'}
            params['state[]'] = sorted(set(v for v in query['state[]'] if v in allowed))
            complete = complete and all(v in allowed for v in query['state[]'])
        return {'origin': source, 'endpoint': u.path, 'params': params, 'params_complete': complete}
    except (ValueError, TypeError, AttributeError):
        return None


def make_receipt(pages, scope, kind, run, observed_at, requester, profile):
    """Return a receipt only from successfully completed actual API.get pages."""
    if not pages or any(p is None for p in pages):
        return None
    first = pages[0]
    cid = numeric_id(scope.removeprefix('course_')) if scope.startswith('course_') else None
    expected = '/api/v1/courses/' + str(cid) + '/assignments'
    if kind != 'assignments':
        aid = numeric_id(kind.removeprefix('assignment_')) if kind.startswith('assignment_') else None
        if not aid:
            return None
        expected += '/' + aid
    if not cid or first['endpoint'] != expected or not instant(run) or not instant(observed_at):
        return None
    principal = numeric_id(requester)
    context = None
    profile_request=profile.get('request') if profile else None
    if principal and profile and profile.get('id') == principal and instant(profile.get('observed_at')) and isinstance(profile_request,dict) and profile_request.get('origin')==first['origin'] and profile_request.get('endpoint')=='/api/v1/users/self/profile' and profile_request.get('params_complete') is True:
        context = {'profile_id': principal, 'profile_hash': profile['hash'], 'profile_observed_at': profile['observed_at'], 'profile_request': profile_request}
    return {'schema': 'campuskeep.assignment-request', 'version': 1, 'method': 'GET',
            'source_origin': first['origin'], 'endpoint': expected, 'params': first['params'],
            'params_complete': all(p['params_complete'] for p in pages),
            'page_count': len(pages), 'page_modes_match': all(p['origin'] == first['origin'] and p['endpoint'] == expected and p['params'] == first['params'] for p in pages),
            'date_adjustment_mode': {'true': 'explicit_true', 'false': 'explicit_false'}.get(first['params'].get('override_assignment_dates'), 'documented_default'),
            'requester': context, 'scope': scope, 'kind': kind,
            'source_run_id': run, 'observed_at': observed_at, 'complete': True}


def regular_bytes(path, root):
    """Reject symlinks/FIFOs and non-regular evidence before opening."""
    path = Path(path); root = Path(root)
    relative = path.relative_to(root)
    flags = os.O_RDONLY
    if sys.platform == 'win32':
        from platform_compat import verify_safe_tree_windows
        path = verify_safe_tree_windows(path)
    else:
        if any(stat.S_ISLNK((root / p).lstat().st_mode) for p in reversed(relative.parents)):
            raise ValueError('unsafe_evidence')
        flags |= os.O_NONBLOCK | os.O_NOFOLLOW
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError('unsafe_evidence')
    fd = os.open(path, flags)
    with os.fdopen(fd, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise ValueError('unsafe_evidence')
        value = stream.read(64 * 1024 * 1024 + 1)
        if len(value) > 64 * 1024 * 1024:
            raise ValueError('oversized_evidence')
        return value


def verify(root, db, row, generation, expected_origin):
    result = {'status': 'UNKNOWN', 'reason': 'missing_request_receipt', 'due_at_state': due_state(row['body'])}
    try:
        candidates = db.execute('SELECT b.*,t.observed_at FROM assignment_bindings b JOIN observation_times t USING(run,scope,kind) WHERE b.scope=? AND b.kind=? AND b.id=? ORDER BY t.observed_at DESC', (row['scope'], row['kind'], row['id'])).fetchall()
        names = ['run', 'scope', 'kind', 'id', 'object_hash', 'snapshot_hash', 'receipt_hash', 'raw_index', 'due_state', 'observed_at']
        candidates = [dict(zip(names, tuple(b))) for b in candidates]
        b = next((b for b in candidates if b['observed_at'] == row['last_seen']), None)
        if not b or not b['receipt_hash']:
            return result
        result.update(status='DEGRADED', reason='binding_mismatch')
        if not generation.get('verified') or b['run'] not in generation.get('valid_run_ids', []):
            result['reason'] = 'not_in_completed_source_round'; return result
        observation = db.execute('SELECT snapshot_hash FROM observations WHERE run=? AND scope=? AND kind=?', (b['run'], b['scope'], b['kind'])).fetchone()
        receipt = db.execute('SELECT body,hash FROM assignment_receipts WHERE run=? AND scope=? AND kind=?', (b['run'], b['scope'], b['kind'])).fetchone()
        if not observation or observation[0] != b['snapshot_hash'] or not receipt or receipt[1] != b['receipt_hash']:
            return result
        r = json.loads(receipt[0])
        keys = {'schema', 'version', 'method', 'source_origin', 'endpoint', 'params', 'params_complete', 'page_count', 'page_modes_match', 'date_adjustment_mode', 'requester', 'scope', 'kind', 'source_run_id', 'observed_at', 'complete'}
        if not isinstance(r, dict) or set(r) != keys or sha(r) != b['receipt_hash'] or r.get('schema') != 'campuskeep.assignment-request' or type(r.get('version')) is not int or r['version'] != 1 or r.get('method') != 'GET' or r.get('scope') != b['scope'] or r.get('kind') != b['kind'] or r.get('source_run_id') != b['run'] or r.get('observed_at') != b['observed_at'] or r.get('complete') is not True:
            return result
        expected = '/api/v1/courses/' + row['scope'].removeprefix('course_') + '/assignments'
        if row['kind'] != 'assignments':
            expected += '/' + row['kind'].removeprefix('assignment_')
        if r.get('source_origin') != origin(expected_origin) or r.get('endpoint') != expected or r.get('params_complete') is not True or r.get('page_modes_match') is not True:
            result['reason'] = 'request_context_incomplete'; return result
        from urllib.parse import urlencode
        if not isinstance(r.get('params'), dict) or type(r.get('page_count')) is not int or r['page_count'] < 1:
            return result
        canonical = page_metadata(r['source_origin'] + expected + '?' + urlencode(r['params'], doseq=True))
        mode = {'true': 'explicit_true', 'false': 'explicit_false'}.get(r['params'].get('override_assignment_dates'), 'documented_default')
        if not canonical or not canonical['params_complete'] or canonical['params'] != r['params'] or r.get('date_adjustment_mode') != mode:
            return result
        principal = r.get('requester')
        if not isinstance(principal, dict) or set(principal) != {'profile_id', 'profile_hash', 'profile_observed_at', 'profile_request'} or numeric_id(principal.get('profile_id')) != principal.get('profile_id'):
            result['reason'] = 'requester_profile_mismatch'; return result
        profile_request=principal['profile_request']
        if not isinstance(profile_request,dict) or profile_request != page_metadata(r['source_origin']+'/api/v1/users/self/profile?per_page=100'):
            result['reason']='requester_profile_transport_unproved'; return result
        profiles = db.execute('SELECT id FROM objects WHERE scope="account" AND kind="profile" AND state!="missing"').fetchall()
        if len(profiles) != 1 or profiles[0][0] != principal['profile_id']:
            result['reason'] = 'requester_profile_mismatch'; return result
        profile = db.execute('SELECT body,hash,last_seen FROM objects WHERE scope="account" AND kind="profile" AND state!="missing" AND id=?', ((principal or {}).get('profile_id'),)).fetchone()
        profile_body = json.loads(profile[0]) if profile else None
        if not isinstance(profile_body, dict) or sha(profile_body) != profile[1] or profile[1] != principal['profile_hash'] or profile[2] != principal['profile_observed_at'] or numeric_id(profile_body.get('id')) != principal['profile_id']:
            result['reason'] = 'requester_profile_mismatch'; return result
        profile_observation = db.execute('SELECT observed_at FROM observation_times WHERE run=? AND scope="account" AND kind="profile"', (b['run'],)).fetchone()
        if not profile_observation or profile_observation[0] != profile[2] or not instant(profile[2]) or instant(profile[2]) > instant(b['observed_at']):
            result['reason'] = 'requester_profile_round_mismatch'; return result
        profile_endpoint = db.execute('SELECT status,checked,last_success FROM endpoints WHERE scope="account" AND name="profile"').fetchone()
        if not profile_endpoint or tuple(profile_endpoint) != ('ok', profile[2], profile[2]):
            result['reason'] = 'requester_profile_not_confirmed'; return result
        if not re.fullmatch(r'[0-9a-f]{64}', b['snapshot_hash']):
            return result
        raw = regular_bytes(Path(root)/'raw'/b['scope']/b['kind']/(b['snapshot_hash']+'.json'), root)
        if hashlib.sha256(raw).hexdigest() != b['snapshot_hash']:
            return result
        data = json.loads(raw); items = data if isinstance(data, list) else [data]
        member = items[b['raw_index']]
        if not isinstance(member, dict) or str(member.get('id')) != row['id'] or sum(isinstance(x, dict) and str(x.get('id')) == row['id'] for x in items) != 1:
            return result
        if member.get('course_id') is not None and str(member['course_id']) != b['scope'].removeprefix('course_'):
            return result
        if sha(member) != b['object_hash'] or row['hash'] != b['object_hash'] or sha(row['body']) != row['hash'] or due_state(member) != b['due_state']:
            return result
        result.update(status='VERIFIED', reason='local_request_raw_object_binding_only', receipt_hash=b['receipt_hash'], snapshot_hash=b['snapshot_hash'], object_hash=b['object_hash'], source_run_id=b['run'], observed_at=b['observed_at'], request_mode=r['date_adjustment_mode'])
        return result
    except (OSError, ValueError, TypeError, KeyError, IndexError, sqlite3.Error):
        return dict(result, status='DEGRADED', reason='unreadable_or_invalid_evidence')


def at_read(root, item, generation, expected_origin):
    result = {'status': 'UNKNOWN', 'reason': 'missing_request_receipt', 'due_at_state': item.get('due_at_state', 'UNKNOWN')}
    try:
        from history_snapshot import history_snapshot
        snap_root = Path(root)
        if snap_root.is_symlink():
            raise ValueError('local_history_unsafe')
        with history_snapshot(snap_root.resolve()) as db:
            cur = db.execute('SELECT * FROM objects WHERE scope=? AND kind="assignments" AND id=?', (item.get('scope'), item.get('key', '').split('/')[-1]))
            raw_row = cur.fetchone()
            if not raw_row:
                return result
            row = dict(zip([col[0] for col in cur.description], raw_row)); row['body'] = json.loads(row['body'])
            if not isinstance(row['body'], dict):
                return dict(result, status='DEGRADED', reason='unreadable_or_invalid_evidence')
            result = verify(root, db, row, generation, expected_origin)
            if result['status'] == 'VERIFIED' and (item.get('due_at') != row['body'].get('due_at') or item.get('due_at_state') != due_state(row['body']) or item.get('assignment_provenance') != result):
                return dict(result, status='DEGRADED', reason='index_binding_mismatch')
            return result
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return dict(result, status='DEGRADED', reason='unreadable_or_invalid_evidence')
