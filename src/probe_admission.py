"""One-designated-assignment admission; no transport, credentials or sync.

Receipts attest observations made by the separately authorized bounded collector.
Hashes establish local linkage, not cryptographic proof of remote authenticity.
Only this module writes probe evidence in the existing canonical source database.
Isolated bootstrap contexts do not activate the collection-backed product gate.
"""
from contextlib import closing
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat
import uuid
from assignment_provenance import instant, numeric_id, origin, packed, sha, due_state, regular_bytes
from source_runtime import completed_generation, confirmation_at_read

SCHEMA = 'campuskeep.isolated-assignment-probe.v1'
PROFILE = {'id'}
ENROLLMENT = {'id','user_id','course_id','course_section_id','type','role','role_id','enrollment_state','root_account_id'}
ASSIGNMENT = {'id','course_id','due_at','unlock_at','lock_at','has_overrides','only_visible_to_overrides','group_category_id'}
NAMES = ('pre_profile','enrollments','assignment','post_profile')
MAX_AGE = dt.timedelta(hours=6)


def require(test, reason):
    if not test:
        raise ValueError(reason)


def exact(value, keys, reason):
    require(isinstance(value,dict) and set(value)==set(keys),reason)


def account_ref(source, principal):
    return sha({'source_origin':source,'principal_id':principal})


def validate(evidence, source, course, assignment, principal, now):
    """Validate an isolated completed scope, never a collection generation."""
    exact(evidence, ('schema','probe_id','source_run_id','source_generation_id','source_origin',
                     'course_id','assignment_id','principal_id','account_ref','session_ref',
                     'completed_at','complete','steps','normalized','normalized_hash','raw_object_hash'), 'probe_schema')
    e=evidence
    require(e['schema']==SCHEMA and e['complete'] is True,'probe_incomplete')
    try:
        require(str(uuid.UUID(e['probe_id']))==e['probe_id'],'probe_id')
        require(str(uuid.UUID(e['session_ref']))==e['session_ref'],'probe_session')
    except (ValueError,TypeError,AttributeError):
        raise ValueError('probe_id_or_session') from None
    require(e['source_origin']==origin(source) and origin(source) is not None,'origin_mismatch')
    require(e['course_id']==course and e['assignment_id']==assignment,'assignment_course_mismatch')
    require(e['principal_id']==principal and e['account_ref']==account_ref(origin(source),principal),'requester_mismatch')
    require(e['source_generation_id']=='isolated:'+e['probe_id'],'source_generation_mismatch')
    start,finish=instant(e['source_run_id']),instant(e['completed_at'])
    require(start is not None and finish is not None and start<=finish<=now and finish-start<=dt.timedelta(seconds=180),'probe_clock')
    exact(e['steps'],NAMES,'probe_steps')
    previous=start;responses=0;clocks=[];values={}
    for name in NAMES:
        step=e['steps'][name]
        exact(step, ('method','source_origin','endpoint','params','source_run_id','source_generation_id','session_ref','complete','pages','raw','raw_hash'), 'step_schema')
        endpoint=('/api/v1/users/self/profile' if name in ('pre_profile','post_profile') else
                  '/api/v1/courses/'+course+('/enrollments' if name=='enrollments' else '/assignments/'+assignment))
        params=({'per_page':100} if name in ('pre_profile','post_profile') else
                {'user_id':principal,'state[]':['active'],'per_page':100} if name=='enrollments' else
                {'override_assignment_dates':'true','per_page':100})
        require(step['method']=='GET' and step['source_origin']==e['source_origin'] and step['endpoint']==endpoint and step['params']==params,'request_contract')
        require(step['source_run_id']==e['source_run_id'] and step['source_generation_id']==e['source_generation_id'] and step['session_ref']==e['session_ref'],'source_generation_or_session_mismatch')
        pages=step['pages']
        require(step['complete'] is True and isinstance(pages,list) and 1<=len(pages)<=5,'page_incomplete')
        require(name=='enrollments' or len(pages)==1,'unexpected_pagination')
        responses+=len(pages)
        for page in pages:
            exact(page,('requested_at','responded_at','status','redirected','tls_verified','final_origin','final_endpoint','final_params','has_next'),'page_schema')
            requested,responded=instant(page['requested_at']),instant(page['responded_at'])
            require(requested is not None and responded is not None and previous<=requested<=responded<=finish and responded-requested<=dt.timedelta(seconds=30),'request_clock')
            require(type(page['status']) is int and page['status']==200 and page['redirected'] is False and page['tls_verified'] is True and page['final_origin']==e['source_origin'] and page['final_endpoint']==endpoint and page['final_params']==params,'http_or_redirect_or_query')
            require(type(page['has_next']) is bool and page['has_next']==(page is not pages[-1]),'pagination_incomplete')
            previous=responded;clocks.append(responded)
        body=step['raw']
        require(sha(body)==step['raw_hash'],'raw_hash_mismatch')
        if name=='enrollments':
            require(isinstance(body,list) and bool(body),'no_active_student')
            ids=[]
            for row in body:
                require(isinstance(row,dict) and set(row)<=ENROLLMENT,'enrollment_allowlist')
                eid=numeric_id(row.get('id'));ids.append(eid)
                require(eid is not None and numeric_id(row.get('user_id'))==principal and numeric_id(row.get('course_id'))==course,'enrollment_identity_mismatch')
                require(row.get('enrollment_state')=='active','enrollment_state')
            require(len(set(ids))==len(ids),'duplicate_enrollment')
            active=[r for r in body if r.get('type')=='StudentEnrollment']
            require(bool(active) and all(numeric_id(r.get('course_section_id')) for r in active),'no_active_student_section')
        elif name in ('pre_profile','post_profile'):
            exact(body,PROFILE,'profile_allowlist')
            require(numeric_id(body['id'])==principal,'identity_continuity_mismatch')
        else:
            require(isinstance(body,dict) and set(body)<=ASSIGNMENT,'assignment_allowlist')
            require(numeric_id(body.get('id'))==assignment and numeric_id(body.get('course_id'))==course,'assignment_course_mismatch')
            require(due_state(body) in ('PRESENT_VALID_TZ','PRESENT_NULL'),'due_field_unproved')
            # Detail 200 under the bound active student is the visibility/access
            # observation. False/malformed visibility signals cannot authorize it.
            for flag in ('has_overrides','only_visible_to_overrides'):
                require(flag not in body or type(body[flag]) is bool,'visibility_shape')
            for field in ('unlock_at','lock_at'):
                require(field not in body or body[field] is None or instant(body[field]) is not None,'access_date_invalid')
        values[name]=body
    require(responses<=8,'response_cap')
    require(all(dt.timedelta(0)<=now-t<=MAX_AGE for t in clocks),'observation_stale')
    normalized={'course_id':course,'assignment_id':assignment,'due_at':values['assignment']['due_at'],
                'due_at_state':due_state(values['assignment'])}
    require(e['normalized']==normalized and sha(normalized)==e['normalized_hash'],'normalized_link_mismatch')
    require(e['raw_object_hash']==sha(values['assignment']),'raw_object_hash_mismatch')
    return {'normalized':normalized,'observed_at':e['steps']['assignment']['pages'][-1]['responded_at'],
            'expires_at':(min(clocks)+MAX_AGE).isoformat(), 'identity':{'status':'CURRENT'},
            'enrollment':{'status':'CURRENT','active_student_membership':True,'section_membership':'CURRENT'}}


def canonical(db, scope, aid, root):
    rows=db.execute('SELECT body,hash FROM objects WHERE scope=? AND kind="assignments" AND id=? AND state!="missing"',(scope,aid)).fetchall()
    profiles=db.execute('SELECT body,hash,last_seen FROM objects WHERE scope="account" AND kind="profile" AND state!="missing"').fetchall()
    require(len(rows)==1 and len(profiles)==1,'canonical_target_or_account_missing')
    body=json.loads(rows[0][0]);profile=json.loads(profiles[0][0])
    require(isinstance(body,dict) and isinstance(profile,dict) and sha(body)==rows[0][1] and sha(profile)==profiles[0][1],'canonical_hash_mismatch')
    require(numeric_id(body.get('id'))==aid,'canonical_target_mismatch')
    require('course_id' not in body or numeric_id(body['course_id'])==scope.removeprefix('course_'),'canonical_course_mismatch')
    principal=numeric_id(profile.get('id'));require(principal is not None,'canonical_profile_invalid')
    snapshots=db.execute('SELECT snapshot_hash FROM observations JOIN observation_times USING(run,scope,kind) WHERE scope="account" AND kind="profile" AND observed_at=?',(profiles[0][2],)).fetchall()
    hashes={row[0] for row in snapshots}
    require(len(hashes)==1,'canonical_profile_raw_anchor_missing')
    snapshot=next(iter(hashes));require(isinstance(snapshot,str) and re.fullmatch(r'[0-9a-f]{64}',snapshot),'canonical_profile_snapshot_hash')
    raw=regular_bytes(Path(root)/'raw/account/profile'/(snapshot+'.json'),root)
    require(hashlib.sha256(raw).hexdigest()==snapshot and json.loads(raw)==profile,'canonical_profile_raw_anchor_mismatch')
    return body, rows[0][1], principal, profiles[0][1]


def connect(root, writable=False):
    root=Path(root)
    path=root/'history.sqlite3';info=path.lstat()
    require(not root.is_symlink() and stat.S_ISREG(info.st_mode) and info.st_nlink==1,'unsafe_database')
    return sqlite3.connect(path.absolute().as_uri()+'?mode='+('rw' if writable else 'ro'),uri=True,timeout=20)


def _evidence_freshness(evidence):
    completed = instant(evidence.get('completed_at'))
    pages = ((evidence.get('steps') or {}).get('assignment') or {}).get('pages') or []
    responded = instant(pages[-1].get('responded_at')) if pages and isinstance(pages[-1], dict) else None
    require(completed is not None and responded is not None, 'probe_clock')
    return (completed, responded)


def bootstrap_connect(root, writable=False):
    """Use one approved private canonical store, without requiring source trust."""
    root=Path(root)
    require(root.is_absolute() and not any(p.is_symlink() for p in (root,*root.parents)), 'unsafe_bootstrap_store')
    directory=root.lstat();database=(root/'history.sqlite3').lstat()
    require(stat.S_ISDIR(directory.st_mode) and stat.S_IMODE(directory.st_mode)==0o700
            and stat.S_ISREG(database.st_mode) and database.st_nlink==1
            and stat.S_IMODE(database.st_mode)==0o600, 'private_bootstrap_store_permissions')
    return connect(root,writable)


def bootstrap_record(evidence, course, aid, expected_origin, now):
    """Fresh pre-profile supplies P; cached identities/dates supply no proof."""
    require(isinstance(evidence,dict), 'probe_schema')
    pre=evidence.get('steps')
    require(isinstance(pre,dict) and isinstance(pre.get('pre_profile'),dict), 'probe_steps')
    raw=pre['pre_profile'].get('raw')
    principal=numeric_id(raw.get('id')) if isinstance(raw,dict) else None
    require(principal is not None, 'profile_allowlist')
    result=validate(evidence,expected_origin,course,aid,principal,now)
    binding={'source_origin':origin(expected_origin),'course_id':course,'assignment_id':aid,
             'principal_id':principal,'source_generation_id':evidence['source_generation_id']}
    return {'schema':'campuskeep.isolated-canonical-context.v1','binding':binding,'evidence':evidence}, result


def admit_bootstrap(root, receipt_path, course_id, assignment_id, expected_origin, now=None):
    """Explicit local admission of NEW isolated evidence; never backfill collection.

    Collection needs no canonical directory. This later local write needs only an
    approved private SQLite destination, not profiles/objects/receipts/generation.
    Independent review of the real collector receipt remains an execution gate.
    """
    now=now or dt.datetime.now(dt.timezone.utc)
    course=numeric_id(course_id);aid=numeric_id(assignment_id)
    require(course is not None and aid is not None, 'designated_target_invalid')
    path=Path(receipt_path);info=path.lstat();parent=path.parent.lstat()
    require(stat.S_IMODE(info.st_mode)==0o600 and stat.S_ISDIR(parent.st_mode)
            and stat.S_IMODE(parent.st_mode)==0o700, 'private_receipt_permissions')
    evidence=json.loads(regular_bytes(path,path.parent))
    record,result=bootstrap_record(evidence,course,aid,expected_origin,now)
    with closing(bootstrap_connect(root,True)) as db:
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS isolated_probe_contexts(probe_id TEXT PRIMARY KEY,body TEXT NOT NULL,hash TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS isolated_probe_targets(origin TEXT,course_id TEXT,assignment_id TEXT,probe_id TEXT NOT NULL,PRIMARY KEY(origin,course_id,assignment_id))')
            old=db.execute('SELECT body,hash FROM isolated_probe_contexts WHERE probe_id=?',(evidence['probe_id'],)).fetchone()
            require(old is None or old==(packed(record),sha(record)), 'probe_id_reuse')
            current=db.execute('SELECT c.probe_id,c.body FROM isolated_probe_targets t JOIN isolated_probe_contexts c USING(probe_id) WHERE t.origin=? AND t.course_id=? AND t.assignment_id=?',(origin(expected_origin),course,aid)).fetchone()
            if current is not None and current[0] != evidence['probe_id']:
                cur_ev = json.loads(current[1])['evidence']
                require(_evidence_freshness(evidence) >= _evidence_freshness(cur_ev), 'probe_rollback_rejected')
            db.execute('INSERT OR IGNORE INTO isolated_probe_contexts VALUES(?,?,?)',(evidence['probe_id'],packed(record),sha(record)))
            db.execute('INSERT OR REPLACE INTO isolated_probe_targets VALUES(?,?,?,?)',(origin(expected_origin),course,aid,evidence['probe_id']))
    return {'status':'VERIFIED','scope':'designated_assignment_only','context_kind':'isolated',**result}


def bootstrap_at_read(root, course_id, assignment_id, expected_origin, now=None):
    """Revalidate CURRENT designated evidence; no automatic Tasks/native activation."""
    result={'status':'UNKNOWN','authoritative':False,'scope':'designated_assignment_only',
            'context_kind':'isolated','reason':'isolated_context_unproved'}
    now=now or dt.datetime.now(dt.timezone.utc)
    try:
        course=numeric_id(course_id);aid=numeric_id(assignment_id)
        require(course is not None and aid is not None and origin(expected_origin) is not None, 'designated_target_invalid')
        with closing(bootstrap_connect(root)) as db:
            db.execute('BEGIN')
            row=db.execute('SELECT c.probe_id,c.body,c.hash FROM isolated_probe_targets t JOIN isolated_probe_contexts c USING(probe_id) WHERE t.origin=? AND t.course_id=? AND t.assignment_id=?',(origin(expected_origin),course,aid)).fetchone()
            require(row is not None, 'isolated_context_missing')
            record=json.loads(row[1]);exact(record,('schema','binding','evidence'),'bootstrap_schema')
            require(sha(record)==row[2], 'bootstrap_hash_mismatch')
            rebuilt,validated=bootstrap_record(record['evidence'],course,aid,expected_origin,now)
            require(record==rebuilt and row[0]==record['evidence']['probe_id'], 'bootstrap_binding_mismatch')
            return dict(result,status='CURRENT',authoritative=True,reason=None,
                        source_generation_id=record['binding']['source_generation_id'],
                        effective_due_at=validated['normalized']['due_at'],evidence_hash=row[2],**validated)
    except (OSError,ValueError,TypeError,KeyError,IndexError,sqlite3.Error):
        return result


def admit(root, receipt_path, course_id, assignment_id, expected_origin, now=None):
    """Explicit local import of one private receipt; never called by sync/GET.

    Target/context must already exist. No backfill, source-generation fabrication,
    normalized source overwrite, local-state write or external operation occurs.
    """
    now=now or dt.datetime.now(dt.timezone.utc)
    course=numeric_id(course_id);aid=numeric_id(assignment_id)
    require(course is not None and aid is not None,'designated_target_invalid')
    path=Path(receipt_path);info=path.lstat();parent=path.parent.lstat()
    require(stat.S_IMODE(info.st_mode)==0o600 and stat.S_ISDIR(parent.st_mode) and stat.S_IMODE(parent.st_mode)==0o700,'private_receipt_permissions')
    evidence=json.loads(regular_bytes(path,path.parent))
    generation=completed_generation(root)
    require(generation.get('verified') is True and generation.get('status') in ('success','success_with_limits'),'canonical_generation_unverified')
    with closing(connect(root,True)) as db:
        with db:
            db.execute('BEGIN IMMEDIATE')
            body,digest,principal,profile_hash=canonical(db,'course_'+course,aid,root)
            result=validate(evidence,expected_origin,course,aid,principal,now)
            require(completed_generation(root)==generation,'generation_changed_during_admission')
            link={'scope':'course_'+course,'assignment_id':aid,'object_hash':digest,'profile_hash':profile_hash,'generation_id':generation['id']}
            record={'evidence':evidence,'link':link}
            db.execute('CREATE TABLE IF NOT EXISTS probe_observations(probe_id TEXT PRIMARY KEY,body TEXT NOT NULL,hash TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS probe_targets(scope TEXT,id TEXT,probe_id TEXT NOT NULL,PRIMARY KEY(scope,id))')
            old=db.execute('SELECT body,hash FROM probe_observations WHERE probe_id=?',(evidence['probe_id'],)).fetchone()
            require(old is None or old==(packed(record),sha(record)),'probe_id_reuse')
            current=db.execute('SELECT o.probe_id,o.body FROM probe_targets t JOIN probe_observations o USING(probe_id) WHERE t.scope=? AND t.id=?',(link['scope'],aid)).fetchone()
            if current is not None and current[0] != evidence['probe_id']:
                cur_ev = json.loads(current[1])['evidence']
                require(_evidence_freshness(evidence) >= _evidence_freshness(cur_ev), 'probe_rollback_rejected')
            db.execute('INSERT OR IGNORE INTO probe_observations VALUES(?,?,?)',(evidence['probe_id'],packed(record),sha(record)))
            db.execute('INSERT OR REPLACE INTO probe_targets VALUES(?,?,?)',(link['scope'],aid,evidence['probe_id']))
    return {'status':'VERIFIED','scope':'designated_assignment_only','normalized_hash':evidence['normalized_hash'],**result}


def at_read(root, item, index, generation, expected_origin, now, provenance):
    result={'schema':'campuskeep.deadline-authority.v1','authoritative':False,'deadline_applicability':'UNKNOWN',
            'outcome':'UNKNOWN_OR_DEGRADED','offline_inputs_current':False,'blockers':['isolated_probe_unadmitted'],
            'identity':{'status':'UNKNOWN'},'enrollment':{'status':'UNKNOWN'},'group_membership':{'status':'UNKNOWN','reason':'local_group_resolver_not_implemented'}}
    try:
        scope=item.get('scope');aid=numeric_id(item.get('key','').split('/')[-1])
        require(isinstance(scope,str) and re.fullmatch(r'course_[1-9][0-9]*',scope) and aid is not None,'target_invalid')
        require(item.get('key')==scope+'/assignments/'+aid and item.get('kind')=='assignments','target_invalid')
        with closing(connect(root)) as db:
            db.execute('BEGIN')
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='probe_targets'").fetchone():return None
            record=db.execute('SELECT o.body,o.hash FROM probe_targets t JOIN probe_observations o USING(probe_id) WHERE t.scope=? AND t.id=?',(scope,aid)).fetchone()
            if record is None:return None
            r=json.loads(record[0]);exact(r,('evidence','link'),'admission_schema')
            require(sha(r)==record[1],'admission_hash_mismatch')
            e=r['evidence']
            if isinstance(e,dict) and isinstance(e.get('normalized'),dict) and sha(e['normalized'])==e.get('normalized_hash'):
                candidate=e['normalized']
                if candidate.get('due_at_state') in ('PRESENT_VALID_TZ','PRESENT_NULL') and (candidate.get('due_at') is None or instant(candidate.get('due_at')) is not None):
                    result['retained_candidate_due_at']=candidate.get('due_at')
            body,digest,principal,profile_hash=canonical(db,scope,aid,root)
            require(r['link']=={'scope':scope,'assignment_id':aid,'object_hash':digest,'profile_hash':profile_hash,'generation_id':generation.get('id')},'canonical_or_generation_link_mismatch')
            # Index is a projection, never authority. Compare its source date
            # and identity before selecting the distinct admitted candidate.
            require(item.get('due_at')==body.get('due_at') and item.get('due_at_state')==due_state(body),'index_link_mismatch')
            require(provenance.get('status')=='VERIFIED','canonical_assignment_receipt_unverified')
            endpoint=db.execute('SELECT status,checked,last_success FROM endpoints WHERE scope=? AND name="assignments"',(scope,)).fetchone()
            require(endpoint is not None and endpoint[0]=='ok' and endpoint[1]==item.get('last_seen') and endpoint[2]==item.get('last_seen'),'canonical_endpoint_not_current')
            source=confirmation_at_read(item,index,generation,now)
            require(source.get('trust_status')=='CURRENT' and generation.get('verified') is True and generation.get('status') in ('success','success_with_limits'),'assignment_source_not_current')
            require(item.get('state') not in ('missing','deleted') and item.get('course_state') not in ('completed','deleted') and item.get('actionability_status','actionable')=='actionable','source_access_not_current')
            v=validate(r['evidence'],expected_origin,scope.removeprefix('course_'),aid,principal,now)
            return dict(result,authoritative=True,deadline_applicability='VERIFIED',outcome='AUTHORITATIVE_EFFECTIVE_DDL',offline_inputs_current=True,blockers=[],
                        identity=v['identity'],enrollment=v['enrollment'],effective_due_at=v['normalized']['due_at'],due_at_state=v['normalized']['due_at_state'],
                        observed_at=v['observed_at'],expires_at=v['expires_at'],scope='designated_assignment_only',evidence_hash=record[1])
    except (OSError,ValueError,TypeError,KeyError,IndexError,sqlite3.Error):
        return result
