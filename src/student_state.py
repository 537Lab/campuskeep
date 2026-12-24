"""Requester-bound desktop observations, separate from personal task progress.

Consumes the existing immutable snapshots and completed desktop receipts. Old
snapshots never acquire a new request contract merely by upgrading the App.
"""
import datetime as dt
import hashlib
import json
import math
import sqlite3
import time
from action_priority import HISTORY_SECONDS, NEAR_SECONDS, project as project_action
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def epoch(value):
    try:
        if isinstance(value, bool): return None
        if isinstance(value, (int, float)):
            dt.datetime.fromtimestamp(value, dt.timezone.utc)
            return value
        parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.timestamp() if parsed.tzinfo else None
    except (TypeError, ValueError, AttributeError, OverflowError, OSError):
        return None


def iso(value):
    return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat() if value is not None else None


FRESH_SECONDS = 6 * 3600


def next_task_change(view, start):
    """First wall-clock boundary after start, shared by both state caches."""
    end = math.inf

    def boundary(at):
        nonlocal end
        if start < at < end:
            end = at

    def observation(value):
        seen = epoch(value)
        if seen is not None:
            boundary(seen - 300)
            boundary(math.nextafter(seen + FRESH_SECONDS, math.inf))

    for task in view.get('tasks', []):
        for key in ('due_epoch', 'personal_due', 'source_due'):
            due = task.get(key)
            if due is not None:
                boundary(due - NEAR_SECONDS)
                boundary(due - 2 * 86400)  # Store.tasks soon bucket
                boundary(due)
                boundary(math.nextafter(due, math.inf))
                boundary(math.nextafter(due + HISTORY_SECONDS, math.inf))
        for key in ('snooze_until', 'source_unlock_at', 'source_lock_at'):
            at = task.get(key)
            if at is not None:
                boundary(at)
                if key == 'source_lock_at':
                    boundary(math.nextafter(at + HISTORY_SECONDS, math.inf))
        observation(task.get('observed_at'))
        for key in ('canvas_status', 'identity_freshness', 'enrollment_freshness'):
            if key in task:
                observation(task[key].get('observed_at'))
        for key in ('source_confirmation', 'submission_confirmation'):
            if key in task:
                for field in ('observation_at', 'item_last_seen', 'checked', 'last_success'):
                    observation(task[key].get(field))
    for row in view.get('source_health', []):
        observation(row.get('checked'))
        observation(row.get('last_success'))
    return end if math.isfinite(end) else None


def enabled(root):
    try:
        return json.loads((Path(root).parent/'config.json').read_text(encoding="utf-8")).get('rc52') is True
    except (OSError, ValueError):
        return False


def rc53_enabled(root):
    try:
        return json.loads((Path(root).parent/'config.json').read_text(encoding="utf-8")).get('rc53') is True
    except (OSError, ValueError, AttributeError):
        return False


def observations(root, origin):
    """Bind each current object to its own complete requester-adjusted response.

    Proof is per course and per source version; a failed later attempt retains
    the last observation, but cannot make it current. No identity is exported.
    """
    records = {}
    try:
        from history_snapshot import history_snapshot
        snap_root = Path(root)
        if snap_root.is_symlink():
            raise ValueError('local_history_unsafe')
        with history_snapshot(snap_root.resolve()) as db:
            rows = db.execute("select scope,id,body,hash,last_seen,state from objects where kind='assignments'").fetchall()
            has_desktop_evidence = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rc2_source_evidence'").fetchone() is not None
            proofs = {}
            for scope, oid, body, digest, seen, state in rows:
                record = {'raw':{}, 'observed_at':seen, 'verified':False, 'reason':'requester_evidence_unavailable', 'state':state}
                records[scope+'/assignments/'+oid] = record
                try:
                    raw = json.loads(body)
                    if not isinstance(raw, dict):
                        raise ValueError('invalid_assignment_object')
                except (ValueError, TypeError):
                    record['reason']='unreadable_assignment_object'; continue
                record['raw'] = raw
                if hashlib.sha256(body.encode()).hexdigest() != digest:
                    record['reason']='source_version_mismatch'; continue
                if not has_desktop_evidence: continue
                binding = db.execute('select run,snapshot_hash,raw_index from assignment_bindings where scope=? and kind=? and id=? and object_hash=? order by rowid desc limit 1', (scope,'assignments',oid,digest)).fetchone()
                if not binding: continue
                run, snapshot, index = binding
                if not isinstance(scope, str) or not scope.startswith('course_') or not scope[7:].isdigit():
                    continue
                if not isinstance(snapshot, str) or len(snapshot) != 64 or any(c not in '0123456789abcdef' for c in snapshot):
                    continue
                identity = (run,scope,snapshot)
                if identity not in proofs:
                    proof = {'valid':False}
                    proofs[identity]=proof
                    try:
                        evidence_row = db.execute('select body from rc2_source_evidence where run=? and scope=?',(run,scope)).fetchone()
                        observation = db.execute('select t.observed_at,o.snapshot_hash,c.complete from observation_times t join observations o using(run,scope,kind) join observation_coverage c using(run,scope,kind) where t.run=? and t.scope=? and t.kind=?',(run,scope,'assignments')).fetchone()
                        if not evidence_row or not observation or observation[1]!=snapshot or observation[2]!=1: continue
                        try:
                            evidence=json.loads(evidence_row[0])
                        except (ValueError, TypeError):
                            record['reason']='unreadable_requester_evidence'; continue
                        if not isinstance(evidence, dict):
                            record['reason']='unreadable_requester_evidence'; continue
                        contract=evidence.get('assignment_contract')
                        confirmed_courses=evidence.get('confirmed_courses')
                        principal=evidence.get('authenticated_profile_id')
                        if not (isinstance(contract, dict) and isinstance(confirmed_courses, list)
                                and contract.get('version')=='rc52' and contract.get('submission_included') is True
                                and contract.get('override_assignment_dates') is True and contract.get('principal_stable') is True
                                and type(principal) is int and contract.get('principal_id')==principal
                                and int(scope[7:]) in confirmed_courses): continue
                        receipts=evidence.get('requests')
                        if not isinstance(receipts, list): continue
                        valid_receipts=[r for r in receipts if isinstance(r, dict) and isinstance(r.get('url'), str)]
                        profiles=[r for r in valid_receipts if urlsplit(r['url']).path=='/api/v1/users/self/profile']
                        relevant=[r for r in valid_receipts if urlsplit(r['url']).path==f'/api/v1/courses/{scope[7:]}/assignments']
                        if len(profiles)!=2 or not relevant: continue
                        urls=[urlsplit(r['url']) for r in profiles+relevant]
                        expected=urlsplit(origin)
                        if any((u.scheme,u.netloc)!=(expected.scheme,expected.netloc) for u in urls): continue
                        query=parse_qs(urlsplit(relevant[0]['url']).query)
                        if query.get('override_assignment_dates')!=['true'] or 'submission' not in query.get('include[]',[]): continue
                        if any(r.get('status')!=200 or not isinstance(r.get('sha256'),str) for r in profiles+relevant): continue
                        at=epoch(observation[0]); pre=epoch(profiles[0].get('observed_at')); post=epoch(profiles[-1].get('observed_at'))
                        if at is None or pre is None or post is None or not pre<=at<=post: continue
                        path=Path(root)/'raw'/scope/'assignments'/(snapshot+'.json')
                        try:
                            if path.is_symlink() or not path.resolve().is_relative_to((Path(root)/'raw').resolve()):
                                record['reason']='unreadable_assignment_snapshot'; continue
                            snapshot_bytes=path.read_bytes()
                            payload=json.loads(snapshot_bytes)
                        except (OSError, ValueError):
                            record['reason']='unreadable_assignment_snapshot'; continue
                        if hashlib.sha256(snapshot_bytes).hexdigest()!=snapshot: continue
                        if not isinstance(payload,list): continue
                        proof.update(valid=True, payload=payload, principal=principal, observed_at=observation[0], run=run)
                    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
                        continue
                proof=proofs[identity]
                if not proof['valid'] or proof['observed_at']!=seen: continue
                payload=proof['payload']
                if type(index) is not int or not 0<=index<len(payload) or payload[index]!=raw: continue
                record.update(verified=True, reason=None, principal=proof['principal'], run=run)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        # Retain readable rows; never turn an unreadable proof into non-submission.
        pass
    try:
        sync=json.loads((Path(root)/'DESKTOP_SYNC.json').read_text(encoding="utf-8"))
        results=sync.get('course_results') if isinstance(sync, dict) else None
        if isinstance(results, dict):
            for key,record in records.items():
                latest=results.get(key.split('/')[0][7:])
                if not isinstance(latest, dict): continue
                record['refresh_incomplete']=bool(latest.get('status') in ('failed','waiting','reading','collected')
                    and (epoch(sync.get('started_at')) or 0)>(epoch(record.get('observed_at')) or 0))
    except (OSError,ValueError,TypeError,AttributeError):
        pass
    return records


def assignment_current_until(raw, proof, clock):
    seen = epoch(proof.get('observed_at'))
    if (proof.get('verified') and not proof.get('refresh_incomplete')
            and proof.get('state') not in ('missing', 'deleted')
            and raw.get('published') is not False and raw.get('hidden') is not True
            and raw.get('hidden_for_user') is not True
            and seen is not None and seen - 300 <= clock <= seen + FRESH_SECONDS):
        return seen + FRESH_SECONDS


def submission(raw, proof, clock=None):
    clock=time.time() if clock is None else clock
    types=raw.get('submission_types') or []
    offline=bool(types) and set(types)<= {'none','on_paper','not_graded'}
    external='external_tool' in types
    sub=raw.get('submission')
    result={'state':'unknown','label':'状态不可用','reason':None,'received':None,'resolved':False,
            'missing':None,'late':None,'graded':False,'needs_resubmission':False,
            'observed_at':proof.get('observed_at'),'current':False,'raw':None,
            'submission_types':types,'group_assignment':bool(raw.get('group_category_id'))}
    until = assignment_current_until(raw, proof, clock)
    if until is not None:
        result.update(current=True, current_until=until)
    if not proof.get('verified'):
        result['reason']='尚无本账户提交记录，请同步课程'
        return result
    if offline:
        result.update(state='no_online',label='无需在线提交')
    if not isinstance(sub,dict) or not sub:
        if not offline:
            result['reason']='Canvas 本次未返回当前学生的 submission'
        return result
    if sub.get('assignment_id')!=raw.get('id') or sub.get('user_id')!=proof.get('principal'):
        result.update(state='unknown',label='状态不可用',reason='提交记录与当前账户或作业不匹配',resolved=False)
        return result
    workflow=sub.get('workflow_state')
    result.update(raw=sub,workflow_state=workflow,submitted_at=sub.get('submitted_at'),graded_at=sub.get('graded_at'),
                  attempt=sub.get('attempt'),submission_type=sub.get('submission_type'),
                  missing=sub.get('missing') if type(sub.get('missing')) is bool else None,
                  late=sub.get('late') if type(sub.get('late')) is bool else None,
                  needs_resubmission=sub.get('redo_request') is True)
    if sub.get('excused') is True:
        result.update(state='excused',label='已豁免',resolved=True)
    elif workflow=='graded':
        received=bool(epoch(sub.get('submitted_at')) is not None and sub.get('submission_type'))
        visible=any(sub.get(field) is not None for field in ('score','grade'))
        result.update(state='graded',label='已评分',graded=True,received=received,
                      grade_visibility='visible' if visible else 'not_returned',
                      resolved=(not result['missing'] or received) and not result['needs_resubmission'])
    elif workflow in ('submitted','pending_review'):
        result.update(state='submitted',label='已提交' if workflow=='submitted' else '已提交 · 待审核',received=True,resolved=not result['needs_resubmission'])
    elif offline:
        pass
    elif external:
        result.update(state='external',label='外部工具 · Canvas 未记录提交',reason='请在作业页查看外部工具状态')
    elif workflow=='unsubmitted' and types:
        if epoch(sub.get('submitted_at')) is not None:
            result.update(reason='Canvas 的提交时间与未提交状态冲突，请核对提交页')
        else:
            result.update(state='unsubmitted',label='未提交' if result['current'] else '待核对 · 上次未提交',received=False)
    else:
        result['reason']='Canvas 未提供可识别的当前提交状态'
    if result['needs_resubmission']:
        result.update(label='需要重新提交' if result['current'] else '待核对 · 上次要求重交',resolved=False)
    return result


def classify(task, clock):
    # Compatibility lanes derive from the same projection as all current views.
    return project_action(task, clock)['task_view']['legacy_group']


def project_tasks(root, tasks, states, origin, clock=None):
    clock=time.time() if clock is None else clock
    records=observations(root,origin)
    sort_dates={}

    for task in tasks:
        state=states.get(task['key'],{})
        task['personal_progress_explicit']='status' in state
        if task.get('kind')=='canvas':
            record=records.get(task['key'],{})
            raw=record.get('raw',{})
            proof=record or {'reason':'source_unavailable'}
            task['status']=state.get('status','todo')
            task['personal_status']=task['status']
            task['canvas_status']=submission(raw,proof,clock)
            task['canvas_submission']=task['canvas_status']['label']
            task['canvas_submission_status']='observed' if proof.get('verified') else 'unavailable'
            task['canvas_submission_value']=task['canvas_status'].get('workflow_state','unknown')
            task['completion_basis']='local_manual' if 'status' in state else 'local_default'
            valid=record.get('verified') is True and 'due_at' in raw and (raw['due_at'] is None or epoch(raw['due_at']) is not None)
            task.update(deadline_authoritative=valid,deadline_actionable=valid and task['canvas_status']['current'],
                        deadline_applicability='REQUESTER' if valid else 'UNKNOWN',deadline_needs_review=not valid,
                        date_observed_at=record.get('observed_at'),date_reason=None if valid else '当前学生适用性尚未核实',
                        canvas_due_state=('none' if raw['due_at'] is None else 'dated') if valid else 'unavailable',
                        recorded_source_due_at=raw.get('due_at',task.get('recorded_source_due_at')),
                        source_due=epoch(raw.get('due_at')),source_due_at=raw.get('due_at'),
                        source_unlock_at=epoch(raw.get('unlock_at')),source_lock_at=epoch(raw.get('lock_at')),
                        source_due_basis='canvas_requester_due' if valid else 'canvas_recorded_due',
                        source_due_basis_label='Canvas 截止日期' if valid else 'Canvas 日期 · 适用性未核实',
                        deadline_authority={'schema':'campuskeep.desktop-requester.v1','authoritative':valid,
                            'effective_due_at':raw.get('due_at'),'source_run_id':record.get('run'),
                            'observed_at':record.get('observed_at'),'reason':None if valid else proof.get('reason')})
            if not task.get('personal_due_override') and task.get('personal_due') is None:
                task.update(due_epoch=epoch(raw.get('due_at')),due_at=raw.get('due_at'),
                            due_basis=task['source_due_basis'],due_basis_label=task['source_due_basis_label'])
            task.update(source_current=task['canvas_status']['current'], source_verified=proof.get('verified') is True,
                        source_object_state=record.get('state'),
                        source_locked_for_user=raw.get('locked_for_user') if proof.get('verified') and type(raw.get('locked_for_user')) is bool else None,
                        source_allowed_attempts=raw.get('allowed_attempts') if proof.get('verified') else None,
                        source_unlock_known='unlock_at' in raw, source_lock_known='lock_at' in raw)
            task['actionable']=bool(proof.get('verified') and task['canvas_status']['current'])
            task['verification_needed']=bool(task['canvas_status']['state']=='unknown')
            task['historical_unknown']=False
        if task.get('personal_due') is not None:
            task.update(due_epoch=epoch(task['personal_due']),due_at=iso(epoch(task['personal_due'])),
                        due_basis='personal_due_override',due_basis_label='个人目标日期')
        task.update(project_action(task,clock,state))
        task['inbox_group']=task['task_view']['legacy_group']
        task['task_lane']={'needs':'schedule','doing':'schedule','complete':'done','history':'archived'}[task['inbox_group']]
        task['bucket']=task['inbox_group']
        sort_due=epoch(task.get('personal_due')) if task.get('status') not in ('done','archived') else None
        if sort_due is None:
            if task.get('kind')!='canvas':
                sort_due=epoch(task.get('due_epoch'))
            elif task.get('deadline_actionable') and not task['personal_work_remaining']:
                sort_due=task['source_due']
        sort_dates[task['key']]=sort_due if sort_due is not None else float('inf')
    return sorted(tasks,key=lambda t:({'needs':0,'doing':1,'complete':2,'history':3}[t['inbox_group']],
        sort_dates[t['key']],t['key']))
