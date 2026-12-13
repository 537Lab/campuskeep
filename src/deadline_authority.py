"""Offline identity clocks and the shared, fail-closed Canvas date contract.

CURRENT denotes local evidence integrity, never deployed-account acceptance.
Isolated admission can activate one server-adjusted observation; no precedence resolver.
"""
from contextlib import closing
import datetime as dt
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from assignment_provenance import (instant, numeric_id, origin, packed, sha,
                                   page_metadata, regular_bytes)
from source_runtime import confirmation_at_read


def identity_receipt(kind, pages, run, observed_at, principal, profile_observed_at=None):
    expected = '/api/v1/users/self/' + kind
    if (kind not in ('profile', 'enrollments') or not pages or any(not p for p in pages)
            or not numeric_id(principal) or not instant(run) or not instant(observed_at)):
        return None
    first = pages[0]
    if any(p['endpoint'] != expected or p['origin'] != first['origin'] or
           p['params'] != first['params'] or p['params_complete'] is not True for p in pages):
        return None
    if kind == 'profile' and len(pages) != 1:
        return None
    if kind == 'enrollments' and not instant(profile_observed_at):
        return None
    return {'schema': 'campuskeep.identity-request', 'version': 1, 'method': 'GET',
            'source_origin': first['origin'], 'endpoint': expected, 'params': first['params'],
            'source_run_id': run, 'observed_at': observed_at, 'principal_id': numeric_id(principal),
            'profile_observed_at': profile_observed_at, 'page_count': len(pages), 'complete': True}


def unknown(reason):
    return {'status': 'UNKNOWN', 'reason': reason}


def observation(root, db, kind, generation, expected_origin, now, stale_hours):
    """Validate own-account transport, raw snapshot, all rows, and independent age."""
    result = unknown('missing_identity_observation')
    if generation.get('verified') is not True or generation.get('status') not in ('success', 'success_with_limits', 'partial_failure'):
        return unknown('no_completed_generation'), None, None
    rows = db.execute('SELECT run,snapshot_hash,observed_at FROM observations JOIN observation_times USING(run,scope,kind) WHERE scope="account" AND kind=? ORDER BY observed_at DESC', (kind,)).fetchall()
    if not rows:
        return result, None, None
    run, snapshot, seen = rows[0]
    result.update(source_run_id=run, observed_at=seen)
    t, finished = instant(seen), instant(generation.get('at'))
    if not t or not finished or t > now + dt.timedelta(minutes=5) or t > finished + dt.timedelta(seconds=2):
        return dict(result, reason='invalid_identity_observation_time'), None, None
    if run not in generation.get('valid_run_ids', []):
        return dict(result, reason='identity_not_in_completed_round'), None, None
    endpoint = db.execute('SELECT status,checked,last_success FROM endpoints WHERE scope="account" AND name=?', (kind,)).fetchone()
    if not endpoint:
        return dict(result, reason='missing_identity_endpoint'), None, None
    if endpoint[0] != 'ok' or generation['status'] == 'partial_failure':
        return dict(result, status='DEGRADED', reason='identity_endpoint_limited'), None, None
    if endpoint[1] != seen or endpoint[2] != seen:
        return dict(result, reason='identity_endpoint_clock_mismatch'), None, None
    receipt = db.execute('SELECT body,hash FROM identity_receipts WHERE run=? AND kind=?', (run, kind)).fetchone()
    if not receipt:
        return dict(result, reason='missing_identity_transport_receipt'), None, None
    r = json.loads(receipt[0])
    keys = {'schema','version','method','source_origin','endpoint','params','source_run_id','observed_at','principal_id','profile_observed_at','page_count','complete'}
    if (not isinstance(r, dict) or set(r) != keys or sha(r) != receipt[1]
            or r['schema'] != 'campuskeep.identity-request' or type(r['version']) is not int or r['version'] != 1
            or r['method'] != 'GET' or r['source_origin'] != origin(expected_origin)
            or r['endpoint'] != '/api/v1/users/self/' + kind or r['source_run_id'] != run
            or r['observed_at'] != seen or not numeric_id(r['principal_id']) or r['complete'] is not True
            or type(r['page_count']) is not int or r['page_count'] < 1 or not isinstance(r['params'], dict)):
        return dict(result, status='DEGRADED', reason='identity_receipt_mismatch'), None, None
    from urllib.parse import urlencode
    canonical = page_metadata(r['source_origin'] + r['endpoint'] + '?' + urlencode(r['params'], doseq=True))
    if not canonical or canonical['params_complete'] is not True or canonical['params'] != r['params'] or r['params'].get('per_page') != 100:
        return dict(result, status='DEGRADED', reason='identity_query_unproved'), None, None
    if kind == 'profile' and (r['page_count'] != 1 or r['params'] != {'per_page':100} or r['profile_observed_at'] is not None):
        return dict(result, status='DEGRADED', reason='profile_query_unproved'), None, None
    if kind == 'enrollments' and (set(r['params']) != {'per_page','state[]'} or
            r['params']['state[]'] != sorted(['active','invited','creation_pending','completed','inactive'])):
        return dict(result, status='DEGRADED', reason='enrollment_query_unproved'), None, None
    if not re.fullmatch(r'[0-9a-f]{64}', snapshot):
        return dict(result, status='DEGRADED', reason='invalid_identity_hash'), None, None
    raw = regular_bytes(Path(root)/'raw/account'/kind/(snapshot+'.json'), root)
    if hashlib.sha256(raw).hexdigest() != snapshot:
        return dict(result, status='DEGRADED', reason='identity_raw_hash_mismatch'), None, None
    body = json.loads(raw)
    if (kind == 'profile' and not isinstance(body, dict)) or (kind == 'enrollments' and not isinstance(body, list)):
        return dict(result, status='DEGRADED', reason='identity_shape_invalid'), None, None
    members = [body] if kind == 'profile' else body
    ids = [numeric_id(m.get('id')) if isinstance(m, dict) else None for m in members]
    if None in ids or len(set(ids)) != len(ids):
        return dict(result, status='DEGRADED', reason='identity_members_invalid'), None, None
    stored = db.execute('SELECT id,body,hash,last_seen FROM objects WHERE scope="account" AND kind=? AND state!="missing"', (kind,)).fetchall()
    if set(ids) != {row[0] for row in stored} or len(stored) != len(ids):
        return dict(result, status='DEGRADED', reason='identity_canonical_set_mismatch'), None, None
    by_id = dict(zip(ids, members))
    for oid, text, digest, last_seen in stored:
        value = json.loads(text)
        if not isinstance(value, dict) or sha(value) != digest or value != by_id[oid] or last_seen != seen:
            return dict(result, status='DEGRADED', reason='identity_raw_object_mismatch'), None, None
    age = max(0, (now-t).total_seconds()/3600)
    result.update(status='CURRENT' if age <= stale_hours else 'STALE',
                  reason=None if age <= stale_hours else 'identity_observation_expired',
                  age_hours=round(age, 4), snapshot_hash=snapshot, receipt_hash=receipt[1])
    return result, body, r


def inputs(root, db, scope, provenance, generation, expected_origin, now, stale_hours=6):
    identity = unknown('identity_unproved'); enrollment = unknown('enrollment_unproved')
    try:
        identity, profile, pr = observation(root, db, 'profile', generation, expected_origin, now, stale_hours)
        enrollment, members, er = observation(root, db, 'enrollments', generation, expected_origin, now, stale_hours)
        if pr and profile and numeric_id(profile.get('id')) != pr['principal_id']:
            identity = dict(identity, status='DEGRADED', reason='profile_principal_mismatch')
        if er:
            if not pr or er['principal_id'] != pr['principal_id'] or er['profile_observed_at'] != pr['observed_at'] or er['source_run_id'] != pr['source_run_id'] or instant(er['observed_at']) < instant(pr['observed_at']):
                enrollment = dict(enrollment, status='STALE' if enrollment['status']=='STALE' else 'DEGRADED', reason='enrollment_principal_context_mismatch')
            elif any(numeric_id(e.get('user_id')) != pr['principal_id'] for e in members):
                enrollment = dict(enrollment, status='DEGRADED', reason='enrollment_user_mismatch')
            else:
                cid = numeric_id(scope.removeprefix('course_')) if isinstance(scope,str) and scope.startswith('course_') else None
                own = [e for e in members if numeric_id(e.get('course_id')) == cid] if cid else []
                active = [e for e in own if e.get('type') == 'StudentEnrollment' and e.get('enrollment_state') == 'active']
                if not active:
                    enrollment = dict(enrollment, status='UNKNOWN', reason='no_proven_active_student_membership')
                elif any(not numeric_id(e.get('course_section_id')) for e in active):
                    enrollment = dict(enrollment, status='UNKNOWN', reason='section_membership_missing')
                else:
                    enrollment['active_student_membership'] = True
                    enrollment['section_membership'] = 'CURRENT' if enrollment['status']=='CURRENT' else enrollment['status']
        for name, value in (('identity',identity),('enrollment',enrollment)):
            if value['status']=='CURRENT' and (not provenance.get('source_run_id') or value.get('source_run_id') != provenance['source_run_id']):
                value.update(status='UNKNOWN',reason=name+'_assignment_round_mismatch')
        if 'section_membership' in enrollment:
            enrollment['section_membership']=enrollment['status']
    except (OSError, ValueError, TypeError, KeyError, IndexError, sqlite3.Error):
        identity = dict(identity,status='DEGRADED',reason='unreadable_identity_evidence')
        enrollment = dict(enrollment,status='DEGRADED',reason='unreadable_identity_evidence')
    return {'identity':identity,'enrollment':enrollment,
            'group_membership':unknown('local_group_resolver_not_implemented')}


def gate(provenance, context, source):
    """All required local links must be current; deployment stays closed here."""
    blockers = []
    if source.get('trust_status') != 'CURRENT': blockers.append('assignment_source_not_current')
    if provenance.get('status') != 'VERIFIED': blockers.append('assignment_provenance_unverified')
    if provenance.get('request_mode') != 'explicit_true': blockers.append('explicit_adjustment_request_unproved')
    if provenance.get('due_at_state') not in ('PRESENT_VALID_TZ','PRESENT_NULL'): blockers.append('due_field_unproved')
    for name in ('identity','enrollment'):
        if context[name]['status'] != 'CURRENT': blockers.append(name+'_not_current')
    ready = not blockers
    # No caller-supplied/index authority flag can certify deployment or stable
    # principal throughout the run. A separately verified acceptance is needed.
    blockers += ['whole_run_principal_stability_unproved', 'deployment_acceptance_unverified']
    return {'schema':'campuskeep.deadline-authority.v1','authoritative':False,
            'deadline_applicability':'UNKNOWN','outcome':'UNKNOWN_OR_DEGRADED',
            'offline_inputs_current':ready,'blockers':blockers,**context}


def at_read(root, item, index, generation, provenance, expected_origin, now):
    from probe_admission import at_read as probe_at_read
    admitted = probe_at_read(root,item,index,generation,expected_origin,now,provenance)
    if admitted is not None:
        return admitted
    context = {'identity':unknown('missing_identity_evidence'), 'enrollment':unknown('missing_enrollment_evidence'),
               'group_membership':unknown('local_group_resolver_not_implemented')}
    try:
        dbpath = Path(root)/'history.sqlite3'
        # Refuse aliases/nonregular local evidence before SQLite can open it.
        import stat
        info = dbpath.lstat()
        if Path(root).is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('unsafe_database')
        with closing(sqlite3.connect('file:'+str(dbpath)+'?mode=ro',uri=True)) as db:
            db.execute('BEGIN')
            context = inputs(root, db, item.get('scope'), provenance, generation, expected_origin, now)
    except (OSError, ValueError, sqlite3.Error):
        context['identity'] = unknown('unreadable_identity_evidence')
        context['enrollment'] = unknown('unreadable_identity_evidence')
    return gate(provenance, context, confirmation_at_read(item,index,generation,now))


def native_date_permitted(task, root=None):
    """Re-read the canonical admission at planning/apply, ignoring cached flags."""
    if task.get('kind') != 'canvas' or task.get('due_basis') == 'personal_due_override':
        return True
    if root is None:
        return False
    from student_state import enabled, observations, epoch
    if enabled(root):
        if task.get('deadline_authoritative') is not True: return False
        from settings import canvas_url
        import time
        record=observations(root,canvas_url()).get(task.get('key'),{})
        observed=epoch(record.get('observed_at'))
        due=epoch(record.get('raw',{}).get('due_at'))
        return bool(record.get('verified') and record.get('state') not in ('missing','deleted')
                    and not record.get('refresh_incomplete') and observed is not None and -300<=time.time()-observed<=21600
                    and task.get('deadline_authoritative') is True and due is not None
                    and due==task.get('due_epoch'))
    from source_runtime import read_object, completed_generation
    from assignment_provenance import at_read as provenance_at_read
    from settings import canvas_url
    from probe_admission import at_read as probe_at_read
    index=read_object(Path(root)/'assistant_shared/STUDY_INDEX.json')
    items=index.get('items',[])
    matches=[i for i in items if isinstance(i,dict) and i.get('key')==task.get('key')] if isinstance(items,list) else []
    if len(matches)!=1:
        return False
    item=matches[0];generation=completed_generation(root)
    proof=provenance_at_read(root,item,generation,canvas_url())
    gate=probe_at_read(root,item,index,generation,canvas_url(),dt.datetime.now(dt.timezone.utc),proof)
    try:
        expected=instant(gate.get('effective_due_at')) if gate else None
        epoch=expected.timestamp() if expected else None
        return bool(gate and gate['authoritative'] is True and task.get('deadline_authoritative') is True
                    and task.get('deadline_authority',{}).get('evidence_hash')==gate['evidence_hash']
                    and task.get('due_epoch')==epoch)
    except (ValueError,TypeError,AttributeError,OverflowError):
        return False
