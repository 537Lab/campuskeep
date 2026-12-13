"""Foreground automation with persisted claims and local reminder lifecycle.

自动同步仅使用已明确授权的课程；Beta 系统通知保持关闭。No timer, credential
access, native permission request or network implementation lives in this module.
"""
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import threading
import time
import uuid


def instant(value):
    """Absolute instant only; naive dates must not inherit the machine timezone."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
            return parsed.timestamp() if parsed.tzinfo else None
        except (ValueError, OverflowError):
            return None
    return None


class Scheduler:
    """Drop-in DailyDriver scheduling; one claim persists before each dispatch.

    The application owns polling. A missed interval is one catch-up attempt, never
    a queue of intervals. All channels use the same workbench setting authority.
    """
    def __init__(self, wb, desktop, files, download, clock=time.time, session=None):
        self.wb, self.desktop, self.files, self.download = wb, desktop, files, download
        self.clock, self.session = clock, session or uuid.uuid4().hex
        self.guard = threading.RLock()
        self.channel = getattr(desktop, 'config', {}).get('app_channel')
        self.setting_key = 'rc55_auto_sync:' + self.channel if self.channel in ('beta', 'stable') else 'rc5_auto_sync'

    def _registered(self, value):
        return self.channel not in ('beta', 'stable') or (
            value.get('authorization_version') == 1
            and value.get('authorization_channel') == self.channel
            and value.get('explicit_consent') is True
            and bool(value.get('authorization_id')))

    def _connection_ready(self):
        if getattr(self.desktop, 'configured', True) is not True:
            return False
        if self.channel not in ('beta', 'stable'):
            return True
        # Metadata only: never test/read the Keychain during foreground polling.
        from channel_credentials import connection_ready
        marker = self.wb.store.setting('channel_canvas_connection', {})
        return connection_ready(marker,self.desktop.config)

    def preferences(self):
        value = self.wb.store.setting(self.setting_key, {})
        if not self._registered(value):
            value = {}
        return dict({'mode': 'manual', 'courses': [], 'interval': 120}, **value,
                    connection_required=not self._connection_ready())

    def configure(self, body):
        mode, courses, interval = body.get('mode'), body.get('courses'), body.get('interval')
        if mode not in ('manual', 'launch', 'periodic'):
            raise ValueError('invalid_sync_mode')
        if type(interval) is not int or interval not in (30, 60, 120, 240):
            raise ValueError('invalid_sync_interval')
        if mode != 'manual':
            if body.get('consent') is not True:
                raise ValueError('automatic_consent_required')
            if (not isinstance(courses, list) or not courses
                    or any(type(c) is not int for c in courses)
                    or len(set(courses)) != len(courses)
                    or not set(courses) <= set(self.desktop.state()['course_scope'])):
                raise ValueError('sync_scope_invalid')
        with self.guard, self.wb.lock:
            old = self.preferences()
            value = dict(mode=mode, courses=list(courses) if mode != 'manual' else [],
                         interval=interval, enabled_at=self.clock(), paused_reason=None,
                         authorization_id=uuid.uuid4().hex, authorization_version=1,
                         authorization_channel=self.channel, explicit_consent=mode != 'manual',
                         recovery_policy='bounded_v1' if mode != 'manual' and body.get('recovery_consent') is True else None,
                         last_attempt=old.get('last_attempt'),
                         attempts=old.get('attempts', []), next_due_at=None,
                         retry_count=0, retry_failure=None, retry_claimed_failure=None, retry_at=None)
            self.wb.store.set_setting(self.setting_key, value)
            if mode != 'manual' and self.desktop.state().get('automatic_stop'):
                self.desktop.save(dict(self.desktop.state(), automatic_stop=None))
        return {'ok': True}

    def _finish_attempt(self, authorization, attempt, paused_reason=None):
        # Dispatch can return after another instance changed/revoked consent.
        # Update only the matching receipt, never replay the old preferences.
        with self.wb.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('select body from settings where key=?', (self.setting_key,)).fetchone()
            current = json.loads(row[0]) if row else {}
            if current.get('authorization_id') != authorization:
                return
            attempts = current.get('attempts', [])
            for item in attempts:
                if item.get('id') == attempt['id']:
                    item['status'] = attempt['status']
            if paused_reason and attempts and attempts[-1].get('id') == attempt['id']:
                current.update(paused_reason=paused_reason, next_due_at=None)
            db.execute('insert or replace into settings values(?,?)', (self.setting_key, json.dumps(current)))

    def tick(self, launch=False):
        with self.guard, self.wb.lock:
            now = self.clock()
            # The SQLite transaction also serializes claims from another instance.
            with self.wb.store.db() as db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('select body from settings where key=?', (self.setting_key,)).fetchone()
                p = dict({'mode': 'manual', 'courses': [], 'interval': 120}, **(json.loads(row[0]) if row else {}))
                def save():
                    db.execute('insert or replace into settings values(?,?)', (self.setting_key, json.dumps(p)))
                if not self._registered(p) or p['mode'] == 'manual':
                    return {'ok': True, 'status': 'disabled'}
                if p.get('paused_reason'):
                    return {'ok': True, 'status': 'paused'}
                if not self._connection_ready():
                    return {'ok': True, 'status': 'connection_required'}
                previous = self.desktop.state()
                if previous.get('automatic_stop'):
                    p.update(paused_reason=previous['automatic_stop'], next_due_at=None)
                    save()
                    return {'ok': True, 'status': 'paused'}
                retry_at = None
                finished = instant(previous.get('finished_at'))
                failure = [previous.get('started_at'), previous.get('finished_at')]
                if previous.get('status') == 'success' and (p.get('retry_count') or p.get('retry_at')):
                    p.update(retry_count=0, retry_failure=None, retry_claimed_failure=None, retry_at=None)
                    save()
                elif (p.get('recovery_policy') == 'bounded_v1' and previous.get('retryable') is True and finished is not None
                      and max(finished, instant(previous.get('started_at')) or finished) >= p.get('enabled_at', now)
                      and failure != p.get('retry_claimed_failure')):
                    if p.get('retry_failure') != failure:
                        count = p.get('retry_count', 0) + 1
                        p.update(retry_count=count, retry_failure=failure,
                                 retry_at=finished + ((300, 900, 3600)[count-1] if count <= 3 else max(3600, p['interval']*60)))
                    retry_at = p['retry_at']
                    p['next_due_at'] = retry_at
                    save()
                    if now < retry_at:
                        return {'ok': True, 'status': 'retry_wait'}
                if retry_at is None and p['mode'] == 'launch' and (not launch or p.get('last_launch_session') == self.session):
                    return {'ok': True, 'status': 'idle'}
                if any(service.state().get('status') == 'running' for service in (self.desktop, self.files, self.download)):
                    return {'ok': True, 'status': 'busy'}
                attempt_times = [instant(p.get('last_attempt')), instant(previous.get('started_at'))]
                last = max((value for value in attempt_times if value is not None), default=None)
                minimum = p['interval'] * 60 if p['mode'] == 'periodic' else 1800
                # A backward clock jump cannot create a storm; wait for the saved instant.
                if retry_at is None and last is not None and now < last + minimum:
                    p['next_due_at'] = last + minimum
                    save()
                    return {'ok': True, 'status': 'cooldown'}
                attempt = {'id': uuid.uuid4().hex, 'at': now, 'session': self.session,
                           'courses': list(p['courses']), 'status': 'claimed'}
                p.update(last_attempt=now, last_launch_session=self.session,
                         next_due_at=now + minimum, retry_at=None, attempts=(p.get('attempts', []) + [attempt])[-100:])
                if retry_at is not None:
                    p['retry_claimed_failure'] = failure
                save()
            # Commit before dispatch: interruption between claim and dispatch is
            # a missed attempt, never permission for a duplicate after restart.
            try:
                result = self.desktop.start({'mode': 'live', 'courses': list(p['courses']), 'consent': True})
            except Exception:
                attempt['status'] = 'dispatch_failed'
                self._finish_attempt(p.get('authorization_id'), attempt, '自动同步未能启动，请检查连接后重新启用。')
                return {'ok': False, 'status': 'paused'}
            attempt['status'] = 'dispatched'
            self._finish_attempt(p.get('authorization_id'), attempt)
            return dict(result or {}, ok=True, status='running', attempt_id=attempt['id'])


def _signature(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32]


def project_changes(root, seen):
    """Compare complete immutable Store snapshots; suppress the first baseline.

    A failed/partial observation never supplies the before side. Observation
    identity plus content versions distinguishes recurring A→B changes while an
    unchanged observation adds no event. Source timestamps are never publication
    claims. Missing objects are retained by Store and never become deletions here.
    """
    from change_feed import project
    root = Path(root)
    path = root / 'history.sqlite3'
    if not path.exists():
        return []
    result, previous, previous_times, legacy_bound = [], {}, {}, set()
    if root.is_symlink():
        return []
    from history_snapshot import history_snapshot
    with history_snapshot(root.resolve()) as db:
        tables = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        if not {'observations', 'observation_times'} <= tables:
            return []
        coverage = {(r, s, k): bool(flag) for r, s, k, flag in db.execute('select run,scope,kind,complete from observation_coverage')} if 'observation_coverage' in tables else {}
        complete = {key for key, flag in coverage.items() if flag}
        if 'rc2_source_evidence' in tables:
            proven = set(db.execute('select run,scope from rc2_source_evidence'))
            complete.update((r, s, k) for r, s, k in db.execute('select run,scope,kind from observations') if (r, s) in proven and (r, s, k) not in coverage)
        rows = db.execute('''select o.run,o.scope,o.kind,o.snapshot_hash,t.observed_at,o.rowid
            from observations o join observation_times t using(run,scope,kind)
            where o.kind in ('assignments','announcements','submissions')''').fetchall()
        rows.sort(key=lambda r: (instant(r[4]) or 0, r[5]))
        for run, scope, kind, version, at, _ in rows:
            if (run, scope, kind) not in complete or instant(at) is None:
                continue
            try:
                raw=(root / 'raw' / scope / kind / (version + '.json')).read_bytes()
                if hashlib.sha256(raw).hexdigest()!=version: raise ValueError('source_version_changed')
                payload = json.loads(raw)
            except (OSError, ValueError):
                # Missing evidence cannot prove the next comparison either.
                previous.pop((scope, kind), None)
                previous_times.pop((scope, kind), None)
                continue
            if not isinstance(payload, list) or any(not isinstance(x, dict) or 'id' not in x for x in payload):
                previous.pop((scope, kind), None)
                previous_times.pop((scope, kind), None)
                continue
            current = {str(x['id']): x for x in payload}
            prior = previous.get((scope, kind))
            prior_at = instant(previous_times.get((scope, kind)))
            previous[(scope, kind)] = dict(prior or {}, **current)
            previous_times[(scope, kind)] = at
            if prior is None:
                continue
            for oid, b in current.items():
                a = prior.get(oid)
                if kind=='submissions' and a is None:
                    continue  # A first submission observation is not a status change.
                event = 'new' if a is None else 'updated'
                fields = (('name', 'description', 'due_at', 'unlock_at', 'lock_at', 'locked_for_user', 'availability_status', 'submission_types', 'allowed_extensions', 'submission') if kind == 'assignments'
                          else ('title', 'message') if kind == 'announcements'
                          else ('workflow_state', 'submitted_at', 'score', 'grade', 'late', 'missing', 'excused'))
                changed = [f for f in fields if a is not None and f in a and f in b and a[f] != b[f]]
                if 'submission' in changed:
                    sa, sb = a.get('submission'), b.get('submission')
                    facts = ('workflow_state', 'submitted_at', 'score', 'grade', 'late', 'missing', 'excused', 'attempt', 'submission_type')
                    if not (isinstance(sa, dict) and isinstance(sb, dict) and any(
                            f in sa and f in sb and sa[f] != sb[f] for f in facts)):
                        changed.remove('submission')
                if a is not None and not changed:
                    continue
                semantic = project(scope, kind, oid, event, a or {}, b)
                legacy_id = semantic['id'] if semantic else None
                if semantic is None:
                    semantic = project(scope, kind, oid, 'new', {}, b)
                labels = []
                if event == 'new':
                    labels = ['新作业' if kind == 'assignments' else '新公告' if kind == 'announcements' else '提交状态首次观察']
                    if kind == 'announcements':
                        published=instant(b.get('posted_at') or b.get('published_at'))
                        if published is None or prior_at is None or not prior_at < published <= instant(at):
                            labels=['首次发现公告']
                else:
                    for names, label in [(('due_at',), '截止日期变化'), (('unlock_at', 'lock_at'), '开放时间变化'),
                                         (('locked_for_user','availability_status'), '提交入口状态变化'),
                                         (('description', 'submission_types', 'allowed_extensions'), '作业要求修改'),
                                         (('name',), '作业标题修改'), (('message',), '公告正文修改'), (('title',), '公告标题修改'),
                                         (('submission',), '提交状态变化')]:
                        if any(f in changed for f in names):
                            labels.append(label)
                    if kind == 'submissions':
                        labels = ['提交状态变化']
                identifier = _signature([scope, kind, oid, run, a, b])
                target_key=semantic['key']
                target_kind=kind
                if kind=='submissions':
                    assignment=b.get('assignment_id') or (a or {}).get('assignment_id')
                    if assignment is None:continue
                    target_key=f'{scope}/assignments/{assignment}'
                    target_kind='assignments'
                is_read = identifier in seen or (legacy_id in seen and legacy_id not in legacy_bound)
                legacy_bound.add(legacy_id)
                result.append(dict(id=identifier, key=target_key, scope=scope, kind=target_kind, source_kind=kind, event=event,
                                   title=semantic['title'], at=at, labels=labels, read=is_read,
                                   date_before=(a or {}).get('due_at'), date_after=b.get('due_at'),
                                   source=semantic['source'], observation_run=run,
                                   source_version=version, changed_fields=changed,
                                   evidence_status='complete_historical_observation'))
    return sorted(result, key=lambda row: instant(row['at']), reverse=True)[:300]


class RecordingNotificationAdapter:
    """Explicit offline test adapter. Never requests permission or calls the OS."""
    offline_mock = True

    def __init__(self):
        self.plans, self.cancellations = [], []

    def plan(self, value):
        self.plans.append(dict(value))

    def cancel(self, identifier):
        self.cancellations.append(identifier)


class ReminderLifecycle:
    """Persist per-channel delivery identity in the existing personal Store.

    In-app cards remain due until acted on. Native plans expire at their trigger;
    Beta notifications are always disabled, regardless of inherited preferences.
    Only an explicitly marked offline mock adapter may receive plan/cancel calls.
    """
    def __init__(self, store, clock=time.time, notification_adapter=None, channel='beta'):
        if notification_adapter is not None and getattr(notification_adapter, 'offline_mock', False) is not True:
            raise ValueError('offline_notification_adapter_required')
        self.store, self.clock, self.adapter, self.channel = store, clock, notification_adapter, channel
        self.guard = threading.RLock()

    def reconcile(self, tasks, states=None):
        states = self.store.task_states() if states is None else states
        now = self.clock()
        key = 'rc55_reminders:' + self.channel
        with self.guard, self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('select body from settings where key=?', (key,)).fetchone()
            saved = json.loads(row[0]) if row else {'active': {}, 'delivered': []}
            old, delivered = saved.get('active', {}), set(saved.get('delivered', []))
            active, fresh, plans, cancellations = {}, [], [], []
            for task in tasks:
                state = states.get(task['key'], {})
                offset = state.get('reminder_offset', task.get('reminder_offset', 'off'))
                custom = state.get('reminder_custom', task.get('reminder_custom'))
                personal = instant(task.get('personal_due'))
                explicit_due = task.get('kind') == 'manual' or task.get('due_basis') == 'personal_due_override'
                submission = task.get('canvas_status') or {}
                source_due_allowed = (task.get('deadline_actionable') is True
                                      and task.get('source_current') is True
                                      and not submission.get('resolved')
                                      and (submission.get('state') in ('unsubmitted', 'no_online')
                                           or submission.get('needs_resubmission') is True))
                due = personal if personal is not None else instant(task.get('due_epoch')) if explicit_due or source_due_allowed else None
                target = None
                if task.get('status') in ('todo', 'doing'):
                    if offset == 'custom':
                        target = instant(custom)
                    elif offset in ('1', '3') and due is not None:
                        target = due - int(offset) * 86400
                task.update(reminder_offset=offset, reminder_custom=custom, reminder_at=target,
                            reminder_state='elapsed' if target is not None and target <= now else 'scheduled' if target is not None else 'off',
                            reminder_due=target is not None and target <= now, reminder_new=False,
                            system_notification_status='disabled_for_channel')
                if target is None:
                    task['reminder_delivery'] = 'off'
                    continue
                identifier = _signature([self.channel, task['key'], due, target])
                item = dict(id=identifier, key=task['key'], due_at=due, trigger_at=target,
                            channel=self.channel, mock_plan=bool(self.adapter and target > now))
                active[task['key']] = item
                if target <= now:
                    if identifier not in delivered:
                        delivered.add(identifier)
                        task['reminder_new'] = True
                        fresh.append(identifier)
                    task['reminder_delivery'] = 'due'
                else:
                    task['reminder_delivery'] = 'scheduled'
                    if self.adapter and (old.get(task['key'], {}).get('id') != identifier or not old.get(task['key'], {}).get('mock_plan')):
                        plans.append(item)
            for task_key, item in old.items():
                replacement = active.get(task_key)
                if item.get('mock_plan') and (not replacement or replacement['id'] != item['id'] or not replacement['mock_plan']):
                    cancellations.append(item['id'])
            contents = dict(active=active, delivered=sorted(delivered),
                            system_notifications='disabled_for_channel')
            if any(saved.get(field) != value for field, value in contents.items()):
                saved = dict(contents, updated_at=now)
                db.execute('insert or replace into settings values(?,?)', (key, json.dumps(saved)))
        if self.adapter:
            for identifier in cancellations:
                self.adapter.cancel(identifier)
            for item in plans:
                self.adapter.plan(item)
        return dict(newly_due=fresh, plans=plans, cancellations=cancellations,
                    system_notifications='disabled_for_channel')
