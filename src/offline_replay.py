"""Offline incremental replay through the existing Canvas store.

This module never contacts Canvas, reads credentials, or claims a live
generation. It applies a captured snapshot to the existing ``sync.Store`` and
the existing ``sync_checkpoint.Checkpoint`` rules, then rebuilds the existing
Study Index projection used by the desktop UI.

The only durable status produced here is ``OFFLINE_REPLAY.json``. In
particular, ``SOURCE_GENERATION.json`` / ``RUN_RESULT.json`` are never written:
an offline replay must not look like a successful online collection.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from platform_compat import lock_file, unlock_file, verify_safe_tree_windows

from sync import Store, atomic, clean, packed
from sync_checkpoint import Checkpoint

SCHEMA = 'campuskeep.offline-replay.v1'
STATUS_SCHEMA = 'campuskeep.offline-replay-status.v1'
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024
MAX_ENDPOINTS = 200
SCOPE = re.compile(r'course_[1-9][0-9]{0,19}')
FILE_FAMILY = re.compile(r'referenced_file_[1-9][0-9]{0,19}')
FAMILIES = {'assignments', 'announcements', 'known_courses'}


class ReplayError(ValueError):
    """A manifest or payload was rejected before any source state was changed."""


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _instant(value):
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed if parsed.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _private_path(root, path):
    path = Path(path).absolute()
    root = Path(root)
    if not path.is_relative_to(root) or not path.resolve().is_relative_to(root):
        raise ReplayError('path_outside_private_root')
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        if part == '..' or current.is_symlink():
            raise ReplayError('symlink_or_parent_path_denied')
    if path.is_file() and path.stat().st_nlink != 1:
        raise ReplayError('hardlink_path_denied')
    return path


def _read_json(path: Path, root=None):
    path = _private_path(root, path) if root is not None else Path(path)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ReplayError('regular_private_payload_required')
            raw = stream.read(MAX_PAYLOAD_BYTES + 1)
    except OSError as error:
        raise ReplayError('payload_unreadable') from error
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise ReplayError('payload_too_large')
    try:
        return json.loads(raw)
    except (UnicodeError, ValueError) as error:
        raise ReplayError('payload_invalid_json') from error


def _payload_hash(payload):
    return hashlib.sha256(packed(clean(payload)).encode()).hexdigest()


def _load_manifest(root: Path, manifest_path: Path):
    manifest_path = Path(manifest_path).absolute()
    if not manifest_path.is_relative_to(root) or not manifest_path.resolve().is_relative_to(root):
        raise ReplayError('manifest_outside_private_root')
    value = _read_json(manifest_path, root)
    if not isinstance(value, dict) or value.get('schema') != SCHEMA:
        raise ReplayError('manifest_schema')
    rounds = value.get('rounds')
    if not isinstance(rounds, list) or not rounds or len(rounds) > 20:
        raise ReplayError('manifest_rounds')
    seen_runs = set()
    endpoints_total = 0
    normalized = []
    for row in rounds:
        if not isinstance(row, dict):
            raise ReplayError('manifest_round')
        round_id = row.get('id')
        run_id = row.get('run_id')
        captured = row.get('captured_at')
        if not isinstance(round_id, str) or not round_id or len(round_id) > 80:
            raise ReplayError('manifest_round_id')
        if not isinstance(run_id, str) or not run_id or len(run_id) > 120 or run_id in seen_runs:
            raise ReplayError('manifest_run_id')
        if _instant(captured) is None:
            raise ReplayError('manifest_captured_at')
        seen_runs.add(run_id)
        endpoints = row.get('endpoints')
        if not isinstance(endpoints, list) or not endpoints:
            raise ReplayError('manifest_endpoints')
        endpoints_total += len(endpoints)
        if endpoints_total > MAX_ENDPOINTS:
            raise ReplayError('manifest_endpoint_limit')
        clean_endpoints = []
        for endpoint in endpoints:
            if not isinstance(endpoint, dict):
                raise ReplayError('manifest_endpoint')
            scope = endpoint.get('scope')
            family = endpoint.get('family')
            relative = endpoint.get('path')
            observed = endpoint.get('observed_at')
            if scope != 'account' and not SCOPE.fullmatch(str(scope or '')):
                raise ReplayError('manifest_scope')
            if family not in FAMILIES and not FILE_FAMILY.fullmatch(str(family or '')):
                raise ReplayError('manifest_family')
            if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
                raise ReplayError('manifest_path')
            payload_path = _private_path(root, manifest_path.parent / relative)
            complete = endpoint.get('complete', family not in ('known_courses',))
            if not isinstance(complete, bool):
                raise ReplayError('manifest_complete')
            if family == 'known_courses' and complete:
                raise ReplayError('course_metadata_must_not_be_complete')
            clean_endpoints.append({'scope': scope, 'family': family, 'path': payload_path,
                                    'observed_at': observed, 'complete': complete,
                                    'relative': relative})
        normalized.append({'id': round_id, 'run_id': run_id, 'captured_at': captured,
                           'endpoints': clean_endpoints})
    return value, normalized


def _validate_payload(endpoint, payload):
    scope, family = endpoint['scope'], endpoint['family']
    if family in ('assignments', 'announcements'):
        if not isinstance(payload, list):
            raise ReplayError('list_payload_required')
        seen = set()
        for row in payload:
            if not isinstance(row, dict):
                raise ReplayError('record_payload_required')
            oid = row.get('id')
            if not isinstance(oid, int) or isinstance(oid, bool) or oid <= 0:
                raise ReplayError('record_identity')
            if str(oid) in seen:
                raise ReplayError('duplicate_record_identity')
            seen.add(str(oid))
            if row.get('course_id') is not None and str(row.get('course_id')) != scope.removeprefix('course_'):
                raise ReplayError('cross_course_payload')
            url = row.get('html_url')
            if url:
                try:
                    parsed = urlsplit(str(url))
                except ValueError as error:
                    raise ReplayError('source_origin_mismatch') from error
                if (parsed.scheme != 'https' or not parsed.hostname
                        or not parsed.path.startswith('/courses/' + scope.removeprefix('course_') + '/')):
                    raise ReplayError('source_origin_mismatch')
        return
    if family == 'known_courses':
        if not isinstance(payload, dict) or not isinstance(payload.get('id'), int):
            raise ReplayError('course_metadata_invalid')
        return
    if not isinstance(payload, dict) or str(payload.get('id')) != family.removeprefix('referenced_file_'):
        raise ReplayError('file_metadata_identity')
    if payload.get('course_id') is not None and str(payload.get('course_id')) != scope.removeprefix('course_'):
        raise ReplayError('cross_course_file')


def _new_changes(db, before_rowid):
    rows = db.execute('select rowid,run,scope,kind,id,event,before,after from changes where rowid>? order by rowid', (before_rowid,)).fetchall()
    output = []
    for _, run, scope, kind, oid, event, before, after in rows:
        b = json.loads(before) if before else {}
        a = json.loads(after) if after else {}
        changed = sorted(key for key in set(b) | set(a) if b.get(key) != a.get(key))
        title = a.get('title') or a.get('name') or a.get('display_name') or a.get('filename') or str(oid)
        output.append({'run': run, 'scope': scope, 'kind': kind, 'id': str(oid),
                       'event': event, 'title': str(title),
                       'changed_fields': changed})
    return output


def _visible_changes(rows):
    return [row for row in rows if row['kind'] in ('assignments', 'announcements')
            or str(row['kind']).startswith('referenced_file_') or str(row['kind']).startswith('assignment_')]


def _version_tables(db):
    # Replay provenance only; source objects remain in the existing Store.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS offline_replay_heads(
            scope TEXT, family TEXT, unit TEXT, observed_at TEXT, version TEXT, state_hash TEXT,
            PRIMARY KEY(scope,family,unit));
        CREATE TABLE IF NOT EXISTS offline_replay_successes(
            run TEXT, scope TEXT, family TEXT, unit TEXT, identity TEXT,
            PRIMARY KEY(run,scope,family,unit));
    """)


def _version(endpoint, payload, run):
    if _instant(endpoint['observed_at']) is None:
        raise ReplayError('manifest_observed_at')
    unit = str(payload['id']) if endpoint['family'] == 'known_courses' else ''
    observed = _instant(endpoint['observed_at']).astimezone(dt.timezone.utc).isoformat()
    version = _payload_hash({'payload': payload, 'complete': endpoint['complete']})
    identity = _payload_hash({'version': version, 'observed_at': observed})
    return (endpoint['scope'], endpoint['family'], unit), (observed, version), (run, identity)


def _state_hash(store_db, key):
    scope, family, unit = key
    params = (scope, family, unit) if family == 'known_courses' else (scope, family)
    clause = ' AND id=?' if family == 'known_courses' else ''
    rows = store_db.execute('SELECT id,body,hash,last_seen,first_missing,state,reason FROM objects '
                            'WHERE scope=? AND kind=?' + clause + ' ORDER BY id', params).fetchall()
    return _payload_hash(rows)


def _prepare(store, root, rounds, injected):
    """Preflight whole families before writes, including conflicting identities.

    Ordering uses endpoint observation instants only. Run IDs and manifest list
    positions carry no chronological authority. Equal instants with different
    content/completeness, or existing unversioned rows, fail closed.
    """
    heads = {tuple(row[:3]): tuple(row[3:]) for row in store.db.execute(
        'select scope,family,unit,observed_at,version,state_hash from offline_replay_heads')}
    drifted = {key for key, head in heads.items() if _state_hash(store.db, key) != head[2]}
    identities = {tuple(row[:4]): row[4] for row in store.db.execute(
        'select run,scope,family,unit,identity from offline_replay_successes')}
    bad = {}
    prepared = {}
    # Every UTC observation group matters, including versions below the head.
    # Seed with the persisted head, then retain every input group during preflight.
    versions = {(key, _instant(head[0])): head[1] for key, head in heads.items()}
    for ri, round_row in enumerate(rounds):
        seen = set()
        for ei, endpoint in enumerate(round_row['endpoints']):
            family, scope = endpoint['family'], endpoint['scope']
            try:
                if family in injected or scope + '/' + family in injected:
                    raise ReplayError('injected_offline_failure')
                payload = _read_json(endpoint['path'], root)
                _validate_payload(endpoint, payload)
                key, head, identity = _version(endpoint, payload, round_row['run_id'])
                if key in seen:
                    raise ReplayError('duplicate_family_in_round')
                seen.add(key)
                if key in drifted:
                    raise ReplayError('stored_family_version_unknown')
                binding = (identity[0],) + key
                if binding in identities and identities[binding] != identity[1]:
                    raise ReplayError('successful_run_identity_conflict')
                group = (key, _instant(head[0]))
                if group in versions and versions[group] != head[1]:
                    raise ReplayError('ambiguous_observation_order')
                versions[group] = head[1]
                previous = heads.get(key)
                if previous is None:
                    params = (scope, family, key[2]) if family == 'known_courses' else (scope, family)
                    clause = ' AND id=?' if family == 'known_courses' else ''
                    if store.db.execute('SELECT 1 FROM objects WHERE scope=? AND kind=?' + clause + ' LIMIT 1', params).fetchone():
                        raise ReplayError('existing_family_version_unknown')
                elif _instant(head[0]) == _instant(previous[0]) and head[1] != previous[1]:
                    raise ReplayError('ambiguous_observation_order')
                if previous is None or _instant(head[0]) > _instant(previous[0]):
                    heads[key] = head
                identities[binding] = identity[1]
                prepared[(ri, ei)] = (payload, key, head, identity)
            except ReplayError as error:
                bad.setdefault((scope, family), str(error))
    return prepared, bad


def _record_version(db, key, head, identity):
    db.execute('INSERT OR REPLACE INTO offline_replay_heads VALUES(?,?,?,?,?,?)',
               key + head + (_state_hash(db, key),))
    db.execute('INSERT OR REPLACE INTO offline_replay_successes VALUES(?,?,?,?,?)',
               (identity[0],) + key + (identity[1],))


def _apply_version(store, endpoint, payload, key, head, identity):
    previous = store.db.execute(
        'SELECT observed_at,version,state_hash FROM offline_replay_heads WHERE scope=? AND family=? AND unit=?', key).fetchone()
    if previous is not None and _state_hash(store.db, key) != previous[2]:
        raise ReplayError('stored_family_version_unknown')
    if previous is not None and _instant(head[0]) < _instant(previous[0]):
        return 'superseded'
    if previous is not None and _instant(head[0]) == _instant(previous[0]):
        if head[1] != previous[1]:
            raise ReplayError('ambiguous_observation_order')
        # Validated unchanged observation: record its identity, never rewrite rows
        # or move last_success/last_seen backwards.
        _record_version(store.db, key, head, identity)
        if endpoint['family'] != 'known_courses':
            store.endpoint(endpoint['scope'], endpoint['family'], 'ok', endpoint['observed_at'], commit=False)
        return 'unchanged'
    def record(db):
        _record_version(db, key, head, identity)
        if endpoint['family'] != 'known_courses':
            store.endpoint(endpoint['scope'], endpoint['family'], 'ok', endpoint['observed_at'], commit=False)
    store.ingest(endpoint['scope'], endpoint['family'], payload, identity[0],
                 complete=endpoint['complete'], observed_at=endpoint['observed_at'],
                 transaction_hook=record, commit=False)
    return 'ingested'


def _apply_families(store, rounds, prepared, rejected):
    groups = {}
    for ri, row in enumerate(rounds):
        for ei, endpoint in enumerate(row['endpoints']):
            groups.setdefault((endpoint['scope'], endpoint['family']), []).append((ri, ei, endpoint))
    outcomes = {}
    for family_key, entries in groups.items():
        reason = rejected.get(family_key)
        if reason is None:
            store.db.execute('BEGIN IMMEDIATE')
            try:
                for ri, ei, endpoint in entries:
                    payload, key, head, identity = prepared[(ri, ei)]
                    before = store.db.execute('select coalesce(max(rowid),0) from changes').fetchone()[0]
                    disposition = _apply_version(store, endpoint, payload, key, head, identity)
                    outcomes[(ri, ei)] = (disposition, _visible_changes(_new_changes(store.db, before)))
                store.db.commit()
            except Exception as error:
                store.db.rollback()
                reason = str(error) if isinstance(error, ReplayError) else type(error).__name__
        if reason is not None:
            # A late failure rolls back every version of this family in THIS
            # invocation, retaining exactly the call's last successful state.
            for ri, ei, endpoint in entries:
                outcomes[(ri, ei)] = ('failed', reason)
            if family_key[1] != 'known_courses':
                store.endpoint(*family_key, 'failed', _now())
    return outcomes


def _validate_root(root):
    if not root.is_dir() or root.resolve() != root:
        raise ReplayError('private_root_required')
    config_path = _private_path(root, root / 'config.json')
    data = _private_path(root, root / 'data')
    if not config_path.is_file() or not data.is_dir():
        raise ReplayError('rc_private_root_required')
    if sys.platform == 'win32':
        for path in (root, data, config_path):
            verify_safe_tree_windows(path)
    elif any(path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077 for path in (root, data, config_path)):
        raise ReplayError('private_permissions_required')
    # The library entry also rejects pre-existing Store/derived-file aliases.
    # Audit coverage is process-wide only in the CLI; no hostile writer may swap
    # components after this scan.
    for directory, dirs, files in os.walk(data, followlinks=False):
        for name in dirs + files:
            _private_path(root, Path(directory) / name)
    config = _read_json(config_path, root)
    if not isinstance(config, dict) or config.get('rc_offline') is not True or config.get('data_root') != str(data):
        raise ReplayError('rc_offline_root_required')
    return config_path, data


def replay(root, manifest_path, *, inject_failures=(), clock=None):
    """Serialize offline writers; the ledger and Store observation commit together."""
    root = Path(root).absolute()
    _validate_root(root)
    lock = _private_path(root, root / 'data' / 'OFFLINE_REPLAY.lock')
    if sys.platform == 'win32':
        verify_safe_tree_windows(lock)
        with open(lock, 'a+b') as fh:
            if not fh.tell(): fh.write(b'\x00'); fh.flush()
            lock_file(fh, exclusive=True)
            try:
                return _replay(root, manifest_path, inject_failures=inject_failures, clock=clock)
            finally:
                unlock_file(fh)
    # O_NOFOLLOW also protects the final component at open time. The private root
    # must have no concurrent hostile filesystem writer (see CLI guard limits).
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        lock_file(fd, exclusive=True)
        return _replay(root, manifest_path, inject_failures=inject_failures, clock=clock)
    finally:
        os.close(fd)


def _replay(root, manifest_path, *, inject_failures=(), clock=None):
    """Apply all rounds, rebuild the local index and write OFFLINE_REPLAY.json.

    ``inject_failures`` is an acceptance/test hook. Entries are ``family`` or
    ``scope/family`` strings; a matched endpoint is reported failed without
    touching its stored rows. It never enables network access.
    """
    root = Path(root).absolute()
    config_path, data = _validate_root(root)
    os.environ['CAMPUSKEEP_CONFIG'] = str(config_path)
    tempfile.tempdir = str(root / 'tmp')
    _private_path(root, root / 'tmp').mkdir(mode=0o700, exist_ok=True)

    manifest, rounds = _load_manifest(root, Path(manifest_path))
    injected = set(inject_failures or ())
    status_path = data / 'OFFLINE_REPLAY.json'
    started = _now()
    status = {'schema': STATUS_SCHEMA, 'mode': 'offline_replay',
              'status': 'failed', 'label': manifest.get('label') or 'offline snapshot',
              'applied_at': started, 'source_captured_at': None,
              'network_requests': 0, 'canvas_requests': 0,
              'ingestion_status': 'failed', 'projection_status': 'not_run',
              'projection_failures': [],
              'change_count': 0, 'changes': [], 'rounds': [], 'courses': [],
              'idempotent': None, 'error': None,
              'note': '离线回放，不是在线同步；未生成 Canvas 采集成功记录。 / Offline replay, not an online sync.'}
    store = None
    try:
        store = Store(data)
        _version_tables(store.db)
        # Revoke reusable scopes before any family transaction can change rows.
        admission = Checkpoint(data, rounds[0]['run_id'], clock=clock)
        for row in rounds:
            for endpoint in row['endpoints']:
                admission.invalidate(endpoint['scope'])
        prepared, rejected = _prepare(store, root, rounds, injected)
        before_rowid = store.db.execute('select coalesce(max(rowid),0) from changes').fetchone()[0]
        outcomes = _apply_families(store, rounds, prepared, rejected)
        # Failure belongs to the invocation, not just the round that exposed it.
        failed_scopes = {rounds[ri]['endpoints'][ei]['scope']
                         for (ri, ei), (disposition, _) in outcomes.items()
                         if disposition == 'failed'}
        previous_hashes = {}
        captured_values = []
        any_failure = False
        any_applied = False
        any_superseded = False
        checkpoint = None
        for ri, round_row in enumerate(rounds):
            captured_values.append(round_row['captured_at'])
            checkpoint = Checkpoint(data, round_row['run_id'], clock=clock)
            round_changes = []
            by_scope = {}
            for ei, endpoint in enumerate(round_row['endpoints']):
                by_scope.setdefault(endpoint['scope'], []).append((ei, endpoint))
            round_hashes = {}
            round_failures = []
            round_applied = 0
            round_unchanged = 0
            round_superseded = 0
            for scope, endpoints in by_scope.items():
                checkpoint.invalidate(scope)
                errors = []
                hashes = []
                superseded = False
                for ei, endpoint in endpoints:
                    family = endpoint['family']
                    disposition, result = outcomes[(ri, ei)]
                    if disposition == 'failed':
                        errors.append([scope, family, result])
                        round_failures.append({'scope': scope, 'family': family, 'reason': result})
                        continue
                    payload, version_key, head, identity = prepared[(ri, ei)]
                    superseded = superseded or disposition == 'superseded'
                    any_superseded = any_superseded or disposition == 'superseded'
                    hashes.append([family, _payload_hash(payload)])
                    round_hashes[(scope, family, version_key[2])] = _payload_hash(payload)
                    round_changes.extend(result)
                    round_applied += disposition == 'ingested'
                    round_unchanged += disposition == 'unchanged'
                    round_superseded += disposition == 'superseded'
                if errors:
                    checkpoint.invalidate(scope)
                    any_failure = True
                elif scope not in failed_scopes and not superseded:
                    checkpoint.complete_scope(scope, {'source': 'OFFLINE_REPLAY',
                                                      'round': round_row['id'],
                                                      'payload_hashes': sorted(hashes)}, [])
                if not errors:
                    any_applied = True
            same = None
            if previous_hashes:
                same = all(previous_hashes.get(key) == value for key, value in round_hashes.items()) and \
                       all(key in round_hashes for key in previous_hashes) and \
                       set(previous_hashes) == set(round_hashes)
            previous_hashes = round_hashes
            status['rounds'].append({'id': round_row['id'], 'run_id': round_row['run_id'],
                                     'captured_at': round_row['captured_at'],
                                     'status': 'partial' if round_failures else 'applied',
                                     'endpoints_applied': round_applied,
                                     'endpoints_unchanged': round_unchanged,
                                     'endpoints_superseded': round_superseded,
                                     'endpoints_failed': round_failures,
                                     'change_count': len(round_changes),
                                     'same_clean_payloads_as_previous': same})
        if not any_failure and not any_superseded and checkpoint is not None:
            checkpoint.finish()
        new_changes = _visible_changes(_new_changes(store.db, before_rowid))
        status['changes'] = new_changes[:50]
        status['change_count'] = len(new_changes)
        status['source_captured_at'] = max(captured_values, key=_instant) if captured_values else None
        status['status'] = 'partial' if any_failure else ('applied' if any_applied else 'failed')
        status['ingestion_status'] = status['status']
        status['idempotent'] = bool(not any_failure and (not new_changes or (
            len(status['rounds']) >= 2 and
            status['rounds'][-1]['same_clean_payloads_as_previous'] is True and
            status['rounds'][-1]['change_count'] == 0)))
        # Course summary is read from the same store the UI uses.
        courses = {}
        for scope, kind, body in store.db.execute("select scope,kind,body from objects where kind='known_courses' and state!='missing'"):
            value = json.loads(body)
            courses[str(value.get('id'))] = {'scope': scope, 'course_id': str(value.get('id')),
                                             'course_code': value.get('course_code'),
                                             'course_name': value.get('name'),
                                             'test_data': value.get('test_data') is True,
                                             'assignments': 0, 'announcements': 0}
        for scope, kind, count in store.db.execute("select scope,kind,count(*) from objects where state!='missing' and kind in ('assignments','announcements') group by scope,kind"):
            cid = str(scope).removeprefix('course_')
            if cid in courses:
                courses[cid]['assignments' if kind == 'assignments' else 'announcements'] = count
        status['courses'] = sorted(courses.values(), key=lambda row: row['course_id'])
        if status['status'] == 'failed':
            status['error'] = 'no_endpoint_applied'
        # A projection can fail after Store has committed. Keep that successful
        # ingestion receipt, and never present a failed PDF index as full success.
        status['projection_failures'] = []
        try:
            from study_portal import build
            projection = build(data)
            status['projection_failures'] = [
                {'key': deck['key'], 'status': deck['index_status'],
                 'error': deck.get('index_error')}
                for deck in projection.get('decks', [])
                if deck.get('index_error') or deck.get('index_status') in (
                    'index_failed', 'original_required_conversion_failed')]
            status['projection_status'] = 'partial' if status['projection_failures'] else 'applied'
        except Exception as error:
            status['projection_status'] = 'failed'
            status['projection_error'] = str(error) if isinstance(error, ReplayError) else type(error).__name__
        if status['projection_status'] != 'applied' and status['status'] == 'applied':
            status['status'] = 'partial'
    except Exception as error:
        status['status'] = 'failed'
        status['error'] = str(error) if isinstance(error, ReplayError) else type(error).__name__
    finally:
        if store is not None:
            try:
                store.db.close()
            except Exception:
                pass
        atomic(status_path, packed(status))
    return status
