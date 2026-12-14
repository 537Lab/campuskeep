"""Read-only local reminder inventory. No config, connector, worker or native calls.

STUDY_INDEX + completed source generation supply source observations; the sole
workbench DB supplies personal state. Never open the canonical DB with SQLite:
SQLite readers can modify WAL shared memory. Read guarded bytes twice, query a
private disposable snapshot, and reject any concurrent change rather than retry.
Dates remain personal/review goals; this adapter never evaluates DDL authority.
"""
import datetime as dt
import json
import math
import os
import re
import sqlite3
import stat
import sys
import tempfile
from pathlib import Path
from platform_compat import is_reparse_or_symlink, verify_safe_tree_windows

from source_runtime import completed_generation, confirmation_at_read, instant, read_object
from study_policy import LABELS, classify, content_hash, positive_canvas_points
from reminder_policy import course_id, preview

ID = re.compile(r'[1-9][0-9]{0,19}')
TRUST_LABELS = {'CURRENT': '本地来源时效已确认 / Current local evidence',
                'STALE': '本地来源已过期 / Stale local evidence',
                'DEGRADED': '本地来源降级或混合 / Degraded or mixed local evidence',
                'UNKNOWN': '本地来源未确认 / Local evidence unknown',
                'PERSONAL': '个人待办 / Personal task'}


def safe_tree(path):
    path = Path(path).absolute()
    return all(not is_reparse_or_symlink(p) for p in (path, *path.parents))


def bytes_at(path, *, optional=False):
    """Bounded regular single-link file, no-follow, stable within the read."""
    path = Path(path)
    if not safe_tree(path):
        raise ValueError('unsafe_local_path')
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional: return None
        raise ValueError('local_state_missing') from None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 64 * 1024 * 1024:
        raise ValueError('unsafe_local_file')
    if sys.platform == 'win32':
        safe_p = verify_safe_tree_windows(path)
        with safe_p.open('rb') as stream:
            value = stream.read(64 * 1024 * 1024 + 1)
        if len(value) > 64 * 1024 * 1024:
            raise ValueError('local_state_changed')
        return value
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('local_state_changed')
        value = stream.read(64 * 1024 * 1024 + 1)
        after = os.fstat(stream.fileno())
    if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns) or len(value) > 64 * 1024 * 1024:
        raise ValueError('local_state_changed')
    return value


def personal_state(root):
    paths = [root / ('workbench.sqlite3' + suffix) for suffix in ('', '-wal', '-journal')]
    before = [bytes_at(p, optional=i > 0) for i, p in enumerate(paths)]
    # An active rollback journal is not a committed snapshot.
    if before[2]: raise ValueError('local_state_busy')
    with tempfile.TemporaryDirectory(prefix='campuskeep-preview-') as temp:
        dest = Path(temp) / 'state.sqlite3'
        for suffix, value in zip(('', '-wal'), before[:2]):
            if value is not None:
                path = Path(str(dest) + suffix)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'wb') as stream: stream.write(value)
        # SQLite can recover committed WAL frames only in this disposable copy.
        db = sqlite3.connect(dest)
        try:
            db.execute('PRAGMA query_only=ON')
            states = {k: json.loads(v) for k, v in db.execute('SELECT key,body FROM task_state')}
            found = db.execute("SELECT body FROM settings WHERE key='content_priorities'").fetchone()
            priorities = json.loads(found[0]) if found else {}
        finally:
            db.close()
    if before != [bytes_at(p, optional=i > 0) for i, p in enumerate(paths)]:
        raise ValueError('local_state_changed')
    if not isinstance(priorities, dict) or any(not isinstance(k, str) or not isinstance(v, dict) for k, v in states.items()):
        raise ValueError('local_state_invalid')
    for state in states.values():
        if 'status' in state and state['status'] not in ('todo', 'doing', 'waiting', 'done', 'archived'): raise ValueError('local_state_invalid')
        if 'native_enabled' in state and type(state['native_enabled']) is not bool: raise ValueError('local_state_invalid')
        if 'native_completed' in state and type(state['native_completed']) is not bool: raise ValueError('local_state_invalid')
        if 'native_id' in state and (not isinstance(state['native_id'], str) or not state['native_id']): raise ValueError('local_state_invalid')
        if 'offsets' in state and (not isinstance(state['offsets'], list) or len(state['offsets']) > 10 or any(type(v) is not int or not 0 <= v <= 43200 for v in state['offsets'])): raise ValueError('local_state_invalid')
        for field in ('pending_native', 'native_missing'):
            if field in state and type(state[field]) is not bool: raise ValueError('local_state_invalid')
        if 'personal_due_override' in state and type(state['personal_due_override']) is not bool: raise ValueError('local_state_invalid')
        for field in ('personal_due', 'due_epoch', 'snooze_until', 'native_due'):
            if state.get(field) is not None and (type(state[field]) not in (int, float) or not math.isfinite(state[field])): raise ValueError('local_state_invalid')
    return states, priorities, before


def epoch(value):
    parsed = instant(value)
    return parsed.timestamp() if parsed else None


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def courses_at(index):
    """Index courses have no course-list observation binding: never claim CURRENT."""
    found = {}
    for c in index.get('courses', []) if isinstance(index.get('courses'), list) else []:
        if not isinstance(c, dict): continue
        identity = str(c.get('course_id', ''))
        if not ID.fullmatch(identity) or c.get('scope') != 'course_' + identity: continue
        label = str(c.get('course_name') or c.get('course') or ('Course ' + identity))[:250]
        if identity in found and found[identity]['label'] != label:
            found[identity]['label'] = '课程名称不一致 / Conflicting course names (ID ' + identity + ')'
        else:
            found[identity] = {'id': identity, 'label': label, 'trust_status': 'UNKNOWN'}
    return sorted(found.values(), key=lambda c: (c['label'], c['id']))


def rows_at(root, index, generation, states, priorities, now):
    rows = []; seen = set()
    read_at = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    for item in index.get('items', []) if isinstance(index.get('items'), list) else []:
        if not isinstance(item, dict): raise ValueError('local_index_invalid')
        if item.get('kind') not in ('assignments', 'announcements'): continue
        key = item.get('key')
        if (not isinstance(key, str) or not isinstance(item.get('title'), str)
                or not re.fullmatch(r'(?:course|group)_[1-9][0-9]{0,19}/' + item['kind'] + r'/[1-9][0-9]{0,19}', key)
                or key in seen): raise ValueError('local_index_invalid')
        seen.add(key)
        if not isinstance(item.get('text', ''), str) or not isinstance(item.get('assessment', {}), (dict, type(None))): raise ValueError('local_index_invalid')
        importance = classify(item)
        override = priorities.get(key)
        if isinstance(override, str) and override in LABELS and (not positive_canvas_points(item) or override == 'graded'):
            importance = dict(importance, category=override, reminder_strategy='multiple' if override in ('graded', 'important', 'review') else 'inbox_only')
        enrollments = item.get('enrollments')
        eligible = item.get('course_state') not in ('completed', 'deleted') and item.get('state') != 'deleted' and isinstance(enrollments, list) and any(isinstance(e, dict) and e.get('enrollment_state') == 'active' for e in enrollments)
        proof = confirmation_at_read(item, index, generation, read_at)
        source_current = proof['trust_status'] == 'CURRENT'
        if item['kind'] == 'assignments':
            kind = 'canvas'; state = states.get(key, {})
            submission = item.get('submission') if isinstance(item.get('submission'), dict) else {}
            subproof = confirmation_at_read(item, index, generation, read_at, submission=True)
            sub_current = subproof['trust_status'] == 'CURRENT'
            workflow = 'excused' if submission.get('excused') is True else submission.get('workflow_state', 'unknown')
            submitted_at = epoch(submission.get('submitted_at'))
            if workflow == 'unsubmitted' and submitted_at is not None:
                workflow = 'unknown'
            # A prior grade/receipt can coexist with an outstanding obligation.
            outstanding = (submission.get('redo_request') is True or
                           workflow == 'graded' and submission.get('missing') is True and
                           not (submitted_at is not None and submission.get('submission_type')))
            submitted = workflow == 'excused' or (workflow in ('submitted', 'graded', 'pending_review') and not outstanding)
            due = None; basis = 'canvas_due_at_unverified_for_user'
            row = {'submission_confirmation': subproof, 'canvas_submission_status': 'confirmed' if sub_current else 'last_known_unconfirmed',
                   'canvas_submission_value': workflow, 'submission_outstanding': outstanding,
                   'status': 'done' if sub_current and submitted else 'todo',
                   'completion_basis': 'canvas_observation' if sub_current and submitted else 'local_default'}
            actionable = eligible and source_current and sub_current and item.get('actionability_status', 'actionable') == 'actionable'
        else:
            # Exactly the existing generated notice-followup boundary, using a
            # guarded cache read instead of importing the model Worker module.
            cache_path = root / 'content_briefs' / ('v1_' + content_hash(item) + '.json')
            cached = read_object(cache_path) if safe_tree(cache_path) else {}
            published = epoch(item.get('published_at'))
            if (not eligible or item.get('state') == 'missing' or cached.get('source_hash') != content_hash(item)
                    or cached.get('status') not in ('ready', 'needs_full') or not cached.get('evidence_quotes')
                    or not published or not 0 <= now - published <= 7 * 86400
                    or (cached.get('importance') not in ('important', 'review') and importance['level'] != 'high')
                    or (not importance['requires_action'] and not cached.get('steps'))): continue
            kind = 'notice_followup'; key = 'notice/' + key; state = states.get(key, {})
            # Missing generation time never creates a new rolling review goal.
            generated = epoch(cached.get('generated_at'))
            due = generated + 86400 if generated and generated <= now + 300 else None
            basis = 'system_review_goal'; row = {'status': 'todo', 'completion_basis': 'local_default'}
            if not positive_canvas_points(item): importance = dict(importance, category='important', level='high', reminder_strategy='multiple')
            actionable = source_current and item.get('actionability_status', 'actionable') == 'actionable'
        if 'status' in state: row.update(status=state['status'], completion_basis='local_manual')
        if kind == 'notice_followup' and state.get('source_hash') and state['source_hash'] != content_hash(item):
            row.update(status='todo', completion_basis='local_default')
        if state.get('personal_due_override') or state.get('personal_due') is not None:
            due = state.get('personal_due'); basis = 'personal_due_override'
        snooze = state.get('snooze_until')
        default_enabled = actionable and number(due) and due > now and row['status'] != 'done' and importance['reminder_strategy'] == 'multiple'
        row.update(key=key, title=item['title'], course=str(item.get('course_name') or item.get('course') or ''), kind=kind,
                   policy=importance, due_epoch=due, due_basis=basis, snooze_until=snooze, eligible=eligible, actionable=actionable,
                   source_confirmation=proof, native_source_trust=proof['trust_status'],
                   native_enabled=state.get('native_enabled', bool(default_enabled)))
        row.update(note=state.get('note', ''), source=item.get('source', ''), source_hash=content_hash(item),
                   offsets=state.get('offsets', [720, 180, 60] if kind == 'notice_followup' else [4320, 1440, 180]))
        rows.append(row)
    for key, state in states.items():
        if not key.startswith('manual/'): continue
        due = state.get('personal_due') if state.get('personal_due_override') or state.get('personal_due') is not None else state.get('due_epoch')
        rows.append(dict(state, key=key, kind='manual', title=str(state.get('title', '')), course=str(state.get('course', '个人 / Personal')),
                         due_epoch=due, due_basis='personal_task', completion_basis='local_manual' if state.get('status') == 'done' else 'local_default', policy=None))
    return rows


def candidate_snapshot(root, policy, *, now):
    root = Path(root)
    empty = {'dataset': 'LOCAL_UNAVAILABLE', 'available': False, 'data_status': 'UNKNOWN', 'courses': [],
             'course_list_status': 'UNKNOWN', 'course_list_note': '课程清单未确认 / Course inventory unconfirmed',
             'note': '本地清单未能安全读取，不能视为零候选；不会用示例替代。 / Local inventory unavailable, not zero candidates; no example fallback.'}
    if not root.is_dir() or not safe_tree(root): return {'preview': dict(preview([], policy, now=now), **empty, total=None, included=None, excluded=None), 'rows': [], 'states': {}}
    index_path = root / 'assistant_shared/STUDY_INDEX.json'
    index = read_object(index_path) if safe_tree(index_path) else {}
    courses = courses_at(index)
    generation = completed_generation(root)
    try:
        if not isinstance(index.get('items'), list): raise ValueError('local_index_missing')
        states, priorities, db_snapshot = personal_state(root)
        rows = rows_at(root, index, generation, states, priorities, now)
        # One bounded attempt; a concurrent sync/edit produces UNKNOWN, no retry.
        if index != read_object(index_path) or generation != completed_generation(root): raise ValueError('local_source_changed')
        paths = [root / ('workbench.sqlite3' + s) for s in ('', '-wal', '-journal')]
        if db_snapshot != [bytes_at(p, optional=i > 0) for i, p in enumerate(paths)]: raise ValueError('local_state_changed')
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, OverflowError):
        return {'preview': dict(preview([], policy, now=now) | empty, courses=courses, total=None, included=None, excluded=None), 'rows': [], 'states': {}}
    names = {c['id']: c['label'] for c in courses}
    for row in rows:
        row['course'] = names.get(course_id(row), row['course'])
    result = preview(rows, policy, now=now)
    statuses = {r['source_trust'] for r in result['items'] if r['kind'] != 'manual'}
    observed = instant(generation.get('at'))
    if not generation.get('verified') or not observed or observed.timestamp() > now + 300: status = 'UNKNOWN'
    elif now - observed.timestamp() > 6 * 3600: status = 'STALE'
    elif generation.get('status') == 'partial_failure': status = 'DEGRADED'
    elif not statuses: status = 'UNKNOWN'
    elif len(statuses) == 1: status = next(iter(statuses))
    else: status = 'DEGRADED'
    public = dict(result, dataset='REAL_LOCAL', available=True, data_status=status, data_status_label=TRUST_LABELS[status],
                courses=courses, course_list_status='UNKNOWN',
                course_list_note='本地缓存课程；清单没有完整课程观察绑定，时效未确认。 / Cached local courses; list freshness is unconfirmed.',
                note='真实本地只读候选；预览与导出计划共用保存策略。实际应用需要明确授权及重新核验。 / Real local read-only candidates; preview and export plan share saved policy. Apply requires explicit authorization and revalidation.')
    return {'preview': public, 'rows': rows, 'states': states}


def inventory(root, policy, *, now):
    return candidate_snapshot(root, policy, now=now)['preview']
