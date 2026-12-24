"""Managed Reminders boundary: read-only plans, explicit reviewed apply only."""
import copy
import json
import sqlite3
import subprocess
import threading
import time

import reminder_export as export
import reminder_local_candidates as local
from settings import URL_SCHEME


def local_detail_url(key): return URL_SCHEME + '://tasks?key=' + str(key)
same_due = export.same_due


class Bridge:
    def __init__(self, store, binary):
        self.store, self.binary = store, str(binary)
        self._lock = threading.RLock()
        self._reviewed_plan = None
        self._current = None
        self._write_permit = None

    def call(self, mode, payload=None, *, _permit=None):
        # Legacy install/sync/raw apply callers cannot reach the native writer.
        if mode == 'install': return {'status': 'installation_requires_separate_acceptance'}
        if mode == 'apply' and (_permit is None or _permit is not self._write_permit):
            return {'status': 'write_authorization_required'}
        try:
            result = subprocess.run([self.binary, mode], input=json.dumps(payload or {}), capture_output=True, text=True, timeout=125)
            value = json.loads(result.stdout)
            return value if isinstance(value, dict) else {'status': 'bridge_unavailable'}
        except (OSError, ValueError, subprocess.TimeoutExpired): return {'status': 'bridge_unavailable'}

    def plan(self, current=None):
        """No native call, local mutation, permission dialog or installation."""
        with self._lock:
            if current is not None: self._current = copy.deepcopy(current)
            plan, _, _ = export.build(self.store.root, self._current, now=time.time())
            self._reviewed_plan = copy.deepcopy(plan)
            return plan

    def inspect(self, *, authorize_read=False):
        if authorize_read is not True: return {'status': 'native_read_authorization_required'}
        with self._lock:
            config = self.store.setting('reminders', {})
            return self.plan(self.call('list', {'calendar_id': config.get('calendar_id')}))

    def sync(self, install=False):
        # Background/status/old UI operations are planning only. A separately
        # authorized minimal acceptance must explicitly inspect then apply.
        if install: return {'status': 'installation_requires_separate_acceptance'}
        return self.plan()

    def _commit(self, baseline, updates, summary, *, import_plan=None):
        """One transaction; failed readback/drift/DB failure cannot half-import."""
        # Never create/open an unsafe replacement store on failed apply.
        if not local.safe_tree(self.store.path): raise ValueError('unsafe_local_state')
        local.bytes_at(self.store.path)
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            current = {k: json.loads(v) for k, v in db.execute('SELECT key,body FROM task_state')}
            if current != baseline: raise ValueError('local_state_changed_before_commit')
            at = time.time()
            if import_plan is not None and not import_plan['planned_at'] <= at <= import_plan['expires_at']:
                return False
            for key, (state, event) in updates.items():
                if state == baseline.get(key, {}): continue
                raw = json.dumps(state, ensure_ascii=False)
                db.execute('INSERT OR REPLACE INTO task_state VALUES(?,?,?)', (key, raw, at))
                db.execute('INSERT INTO events VALUES(?,?,?,?)', (at, event, key, raw))
            if summary is not None:
                db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('reminders_status', json.dumps(summary)))
        return True

    def apply(self, expected_digest, *, authorize_write=False):
        with self._lock:
            if authorize_write is not True: return {'status': 'write_authorization_required'}
            plan = self._reviewed_plan
            if not plan or plan['status'] != 'ready' or expected_digest != plan['digest']:
                return {'status': 'reviewed_plan_required'}
            now = time.time()
            if not plan['planned_at'] <= now <= plan['expires_at']: return {'status': 'plan_expired'}
            # Native edits and local source/policy drift are checked immediately
            # before the only writer call. The caller cannot supply payloads.
            current = self.call('list', {'calendar_id': plan['calendar_id']})
            now = time.time()
            if not plan['planned_at'] <= now <= plan['expires_at']: return {'status': 'plan_expired'}
            latest, imports, states = export.build(self.store.root, current, now=now, cutoff=plan['planned_at'])
            if latest['digest'] != plan['digest']: return {'status': 'plan_changed', 'plan': latest}
            if imports:
                try:
                    updates = {k: (s, 'native_observed') for k, s in imports.items()}
                    if not self._commit(states, updates, None, import_plan=plan): return {'status': 'plan_expired'}
                except (OSError, ValueError, sqlite3.Error): return {'status': 'local_commit_failed'}
                self._reviewed_plan = None; self._current = current
                return {'status': 'native_observed_replan_required', 'external_writes': False}
            if not latest['payloads']: return {'status': 'ready', 'updated': 0, 'external_writes': False}
            # Catch policy/local data edits made while the native read completed.
            again, _, _ = export.build(self.store.root, current, now=time.time(), cutoff=plan['planned_at'])
            if again['digest'] != plan['digest']: return {'status': 'plan_changed', 'plan': again}
            if not plan['planned_at'] <= time.time() <= plan['expires_at']: return {'status': 'plan_expired'}
            payload = {'calendar_id': plan['calendar_id'], 'tasks': latest['payloads'],
                       'write_authorized': True, 'plan_version': export.VERSION, 'plan_digest': plan['digest'],
                       'plan_json': export.contract_json(latest)}
            permit = object(); self._write_permit = permit
            try: result = self.call('apply', payload, _permit=permit)
            finally: self._write_permit = None
            # Once any write was attempted, the plan cannot be replayed.
            self._reviewed_plan = None
            if not isinstance(result, dict) or result.get('status') != 'ready': return result
            if result.get('calendar_id') != plan['calendar_id']:
                return {'status': 'invalid_native_readback_scope', 'local_state_committed': False}
            try: native = export.native_rows(result)
            except ValueError: return {'status': 'invalid_native_readback'}
            updates = {}; mismatches = []
            for wanted in latest['payloads']:
                key = wanted['key']; n = native.get(key)
                expected = [v for v in wanted['alarm_epochs'] if v > time.time()]
                actual = [v for v in n['alarms'] if v > time.time()] if n else []
                if wanted.get('alarms_only') and isinstance(wanted.get('managed_alarm_epochs'), list):
                    managed_future = [v for v in wanted['managed_alarm_epochs'] if v > time.time()]
                    matched = bool(n) and not any(any(abs(m - a) < 2 for a in actual) for m in managed_future)
                else:
                    matched = n and len(expected) == len(actual) and all(any(abs(x - y) < 2 for y in actual) for x in expected)
                if matched and not wanted.get('alarms_only'):
                    matched = n['completed'] == wanted['completed'] and same_due(n.get('due_epoch'), wanted['due_epoch'])
                if not matched: mismatches.append(key); continue
                state = copy.deepcopy(states.get(key, {}))
                if wanted.get('alarms_only'):
                    state.update(native_id=n['id'], native_alarms=n['alarms'], native_error=None)
                    event = 'native_source_alarms_paused'
                else:
                    state.update(native_id=n['id'], native_due=n.get('due_epoch'), native_completed=n['completed'],
                                 native_sync_at=time.time(), native_alarms=n['alarms'], native_desired=wanted,
                                 pending_native=False, native_error=None)
                    event = 'native_synced'
                updates[key] = (state, event)
            if mismatches: return dict(result, status='alarm_verification_failed', alarm_mismatches=mismatches, local_state_committed=False)
            blocked = [{'key': a['key'], 'reason': a['reasons'][0]} for a in latest['items'] if not a['included'] and a['reasons']]
            summary = {'status': 'ready', 'at': time.time(), 'updated': len(latest['payloads']), 'plan_digest': plan['digest'],
                       'source_blocked': blocked, 'source_gate': 'blocked' if blocked else 'current', 'alarm_mismatches': []}
            try: self._commit(states, updates, summary)
            except (OSError, ValueError, sqlite3.Error): return dict(result, status='local_commit_failed', local_state_committed=False)
            self._current = copy.deepcopy(result)
            return dict(result, **summary)
