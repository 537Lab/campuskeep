"""Read-only export planning over exactly the preview's saved policy/snapshot.

Native inventory is supplied, never fetched here. Excluded items are never full
writer input; narrowly scoped safety actions only pause existing alarms.
"""
import copy
import hashlib
import json
import re

import reminder_local_candidates as local
import reminder_preferences as preferences
from reminder_policy import finite
from settings import URL_SCHEME

VERSION = 1
MAX_PLAN_AGE = 120
USER_EXCLUSIONS = {'category', 'type', 'course'}


def same_due(a, b):
    # EventKit writes due components only through the minute. Compare that
    # precision without treating adjacent minutes as the same personal target.
    return a is None and b is None or a is not None and b is not None and a // 60 == b // 60


def stable(value):
    if isinstance(value, dict):
        return {k: stable(v) for k, v in value.items() if k not in ('evaluated_at', 'age_hours')}
    if isinstance(value, list): return [stable(v) for v in value]
    return value


def digest(value):
    return hashlib.sha256(json.dumps(stable(value), sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def contract_json(plan):
    """Exact UTF-8 receipt checked by the helper, independent of JSON encoders."""
    content = {k: v for k, v in plan.items() if k not in ('digest', 'planned_at', 'expires_at')}
    return json.dumps(stable(content), sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), allow_nan=False)


def native_rows(current):
    if not isinstance(current, dict) or current.get('status') != 'ready': raise ValueError('native_snapshot_unavailable')
    if not isinstance(current.get('calendar_id'), str) or not current['calendar_id']: raise ValueError('native_snapshot_invalid')
    rows = current.get('reminders')
    if not isinstance(rows, list) or len(rows) > 300: raise ValueError('native_snapshot_invalid')
    found = {}
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('key'), str) or not row['key']
                or len(row['key']) > 200 or '\n' in row['key'] or row['key'] in found
                or not isinstance(row.get('id'), str) or not row['id'] or type(row.get('completed')) is not bool
                or not isinstance(row.get('alarms'), list) or any(not finite(a) for a in row['alarms'])
                or row.get('due_epoch') is not None and not finite(row['due_epoch'])):
            raise ValueError('native_snapshot_invalid')
        found[row['key']] = copy.deepcopy(row)
    return found


def desired(row, state, native, cutoff):
    due = row.get('due_epoch') if finite(row.get('due_epoch')) else None
    completed = row.get('status') == 'done'
    offsets = row.get('offsets', [4320, 1440, 180])
    alarms = [] if completed or due is None else [due - m * 60 for m in offsets if due - m * 60 > cutoff]
    if not completed and finite(row.get('snooze_until')) and row['snooze_until'] > cutoff:
        alarms.append(row['snooze_until'])
    label = (row.get('policy') or {}).get('label', '个人待办 / Personal task')
    notes = ('个人目标/核对时间 / Personal target or review goal: ' + str(due) + '\n'
             'Canvas 日期适用性未确认 / Canvas date applicability unconfirmed.\n'
             '来源 / Source: ' + str(row.get('source') or '') + '\n'
             '本地详情 / Local detail: ' + URL_SCHEME + '://tasks?key=' + row['key'] + '\n'
             '勾选完成不代表向 Canvas 提交 / Personal completion is not Canvas submission.\n' + str(row.get('note') or ''))
    return {'key': row['key'], 'title': label + ' · ' + row.get('course', '') + ' · ' + row.get('title', ''),
            'notes': notes, 'completed': completed, 'due_epoch': due, 'alarm_epochs': sorted(set(alarms)),
            'update_alarms': True, 'allow_create': not bool(state.get('native_id')),
            # Existing titles/labels and both generated/personal note sections are
            # preserved verbatim. Local pending progress/goal edits still apply.
            'preserve_content': native is not None}


def observation_updates(rows, states, native):
    """Prospective personal imports only. The planner never commits these."""
    changes = {}
    for row in rows:
        key = row['key']; old = states.get(key, {}); state = copy.deepcopy(old); n = native.get(key)
        if old.get('native_id') and n is None:
            state.update(native_missing=True, pending_native=False)
        elif n:
            state.pop('native_missing', None)
            if not state.get('pending_native'):
                if 'native_completed' not in state or n['completed'] != state['native_completed']:
                    state.update(status='done' if n['completed'] else 'todo', native_completed=n['completed'])
                    if row['kind'] == 'notice_followup': state['source_hash'] = row['source_hash']
                a, b = n.get('due_epoch'), state.get('native_due')
                same = same_due(a, b)
                if 'native_due' not in state or not same:
                    # A previously automated Canvas date without a baseline is
                    # not evidence of a user's personal target. Record baseline
                    # only, unless this row already has a personal date origin.
                    if 'native_due' in state or row['kind'] == 'manual' or row.get('due_basis') == 'personal_due_override':
                        state.update(personal_due=a, personal_due_override=True)
                    state['native_due'] = a
            state['native_id'] = n['id']
        if state != old: changes[key] = state
    return changes


def _managed_alarm_epochs(state):
    desired_state = state.get('native_desired') if isinstance(state, dict) else None
    if not isinstance(desired_state, dict):
        return None
    raw = desired_state.get('alarm_epochs')
    if not isinstance(raw, list):
        return None
    return sorted({float(v) for v in raw if finite(v)})


def _needs_pause_alarms(native_alarms, managed_epochs):
    if not native_alarms:
        return False
    if managed_epochs is None:
        return True
    return any(any(abs(a - m) < 2.0 for m in managed_epochs) for a in native_alarms if finite(a))


def _pause_payload(key, managed_epochs):
    payload = {'key': key, 'alarms_only': True, 'allow_create': False, 'alarm_epochs': [], 'update_alarms': True}
    if managed_epochs is not None:
        payload['managed_alarm_epochs'] = managed_epochs
    return payload


def build(root, current=None, *, now, cutoff=None):
    cutoff = now if cutoff is None else cutoff
    prefs = preferences.snapshot()
    snapshot = local.candidate_snapshot(root, prefs['values'], now=now)
    view, rows, states = snapshot['preview'], snapshot['rows'], snapshot['states']
    native = {}; native_status = 'UNKNOWN'; native_error = None
    if current is not None:
        try: native = native_rows(current); native_status = 'CURRENT_SNAPSHOT'
        except ValueError as error: native_error = str(error)
    actions = []; payloads = []; imports = {}
    available = view['available'] and prefs['values'] is not None and native_error is None
    for row, decision in sorted(zip(rows, view['items']), key=lambda pair: pair[0]['key']):
        key = row['key']; n = native.get(key); state = states.get(key, {})
        action = 'skip'; reasons = list(decision['reasons']); payload = None
        # Policy may include overdue work for review. It must not create or
        # retain alarms once both the target and any snooze have elapsed.
        if (finite(row.get('due_epoch')) and row['due_epoch'] <= now
                and not (finite(row.get('snooze_until')) and row['snooze_until'] > now)):
            reasons.append('expired')
        if decision['included'] and 'expired' not in reasons:
            if not available: reasons.append('plan_unavailable')
            elif native_status != 'CURRENT_SNAPSHOT': action = 'upsert'; reasons.append('native_snapshot_required')
            elif changes := observation_updates([row], states, native):
                imports.update(changes)
                action = 'leave'; reasons.append('native_observation_requires_replan')
            elif state.get('native_missing') or state.get('native_id') and not n:
                action = 'leave'; reasons.append('native_removed_no_recreate')
            else:
                wanted = desired(row, state, n, now)
                # Content is immutable for an existing row; title/notes drift must
                # never turn a user label/note edit into an automated rewrite.
                matches = n and n['completed'] == wanted['completed'] and same_due(n.get('due_epoch'), wanted['due_epoch']) and sorted(n['alarms']) == wanted['alarm_epochs']
                if matches: action = 'leave'; reasons.append('already_matches')
                else: action = 'update' if n else 'create'; payload = wanted; reasons.append('selected_by_saved_policy')
        elif (available and n and n['alarms'] and not USER_EXCLUSIONS.intersection(reasons)
              and ({'submitted', 'local_done', 'disabled', 'archived', 'no_target', 'expired'}.intersection(reasons)
                   or row['kind'] != 'manual' and {'source_unknown', 'submission_unknown', 'date_unknown', 'inactive'}.intersection(reasons))):
            managed_epochs = _managed_alarm_epochs(state)
            if _needs_pause_alarms(n['alarms'], managed_epochs):
                action = 'pause_alarms'; payload = _pause_payload(key, managed_epochs)
                reasons.append('existing_source_alarms_only')
            else:
                action = 'leave'; reasons.append('user_alarms_only')
        actions.append(dict(decision, action=action, reasons=reasons))
        if payload: payloads.append(payload)
    # A missing index is not deletion. Existing managed source rows may only
    # lose alarms. With unknown policy/native input even this action is blocked.
    if prefs['values'] is not None and native_error is None:
        known = {row['key'] for row in rows}
        excluded_ids = set(prefs['values']['excluded_course_ids'])
        for key, n in sorted(native.items()):
            if key in known or not re.fullmatch(r'(?:notice/)?(?:course|group)_[1-9][0-9]{0,19}/(?:assignments|announcements)/[1-9][0-9]{0,19}', key): continue
            identity = local.course_id({'key': key})
            # Exact user course exclusions never reach any writer input.
            kind = 'notice_followup' if key.startswith('notice/') else 'canvas'
            managed_epochs = _managed_alarm_epochs(states.get(key, {}))
            pause = _needs_pause_alarms(n['alarms'], managed_epochs) and identity not in excluded_ids and kind in prefs['values']['types']
            actions.append({'key': key, 'included': False, 'kind': 'retained_source', 'source_trust': 'UNKNOWN',
                            'submission_trust': 'UNKNOWN', 'action': 'pause_alarms' if pause else 'leave',
                            'reasons': ['cached_source_task_unavailable']})
            if pause: payloads.append(_pause_payload(key, managed_epochs))
    actions.sort(key=lambda a: a['key'])
    payloads.sort(key=lambda p: p['key'])
    counts = {name: sum(a['action'] == name for a in actions) for name in ('create', 'update', 'leave', 'delete', 'skip', 'pause_alarms', 'upsert')}
    safety_only = bool(payloads) and all(p.get('alarms_only') for p in payloads) and prefs['values'] is not None and native_error is None
    plan = {'version': VERSION, 'status': 'ready' if (available or safety_only) and native_status == 'CURRENT_SNAPSHOT' else 'plan_unavailable' if not available else 'native_snapshot_required',
            'policy_revision': prefs['revision'], 'policy_status': prefs['status'], 'policy_digest': digest(prefs['values']),
            'data_digest': digest({'rows': rows, 'states': states, 'available': view['available']}),
            'native_digest': digest(current), 'native_status': native_status, 'native_error': native_error,
            'counts': counts, 'selected_keys': sorted(d['key'] for d in view['items'] if d['included']),
            'items': actions, 'trust_state': view['data_status'], 'course_list_status': view['course_list_status'],
            'effective_ddl': 'DEFERRED', 'delete_supported': False, 'external_writes': False,
            'import_keys': sorted(imports), 'payloads': payloads,
            'scope_digest': digest(str(root)), 'calendar_id': current.get('calendar_id') if native_status == 'CURRENT_SNAPSHOT' else None}
    plan['digest'] = digest(plan)
    # Clock metadata is outside the content digest. Apply uses its retained
    # server-side cutoff, re-evaluates CURRENT at actual now, and enforces TTL.
    plan.update(planned_at=cutoff, expires_at=cutoff + MAX_PLAN_AGE)
    return plan, imports, states
