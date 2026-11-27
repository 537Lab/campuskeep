"""Offline-only recovery contract tests; all data and credentials are synthetic."""
import copy
import importlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))


def canonical_contract():
    return {'schema': 1, 'project': 'synthetic-campuskeep', 'task': 'offline-slice',
            'slice': 'implementation', 'epoch': 1, 'revision': 1, 'enabled': True,
            'state': 'WAITING_QUOTA', 'writer': 'Lead2',
            'target': {'profile': 'default', 'session': 'local-synthetic-lead2',
                       'provider': 'openai-codex', 'model': 'gpt-6.1-sol'},
            'checkpoint': {'id': 'ckpt-1', 'source': 'a' * 40, 'evidence': 'b' * 40,
                           'sha256': 'c' * 64, 'last_success': 'safe-read-complete'},
            'action': 'CONTINUE_SAFE_OFFLINE', 'pending_effects': [],
            'remaining_rounds': 3, 'max_resumes': 1, 'not_before': 0}


def observation(now=1000, primary=False, secondary=True):
    return {'observed_at': now, 'provider': 'openai-codex', 'model': 'gpt-6.1-sol',
            'entries': [{'id': 'mock-A', 'account': 'fingerprint-A', 'auth': 'OK',
                         'allowed': primary, 'reset_at': 1100, 'model_cooldowns': {}},
                        {'id': 'mock-B', 'account': 'fingerprint-B', 'auth': 'OK',
                         'allowed': secondary, 'reset_at': 1200, 'model_cooldowns': {}}]}


class FakeGateway:
    """Only transport/receipt simulation. The recovery engine and SQLite journal are real."""
    def __init__(self, path):
        self.path = path
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS inputs(id TEXT PRIMARY KEY, body TEXT)')
        self.busy = False
        self.approval = False
        self.other_writer = False
        self.lost_ack = False
        self.before_submit: Optional[Callable[[], None]] = None
        self.on_snapshot: Optional[Callable[[], None]] = None

    def db(self):
        return sqlite3.connect(self.path, timeout=5)

    def snapshot(self, target):
        if self.on_snapshot:
            self.on_snapshot()
        return {'target': target, 'running': self.busy, 'pending': [],
                'prompts': [{}] if self.approval else [], 'pending_connection': None,
                'other_writer': self.other_writer}

    def submit(self, target, text, submission_id):
        if self.before_submit:
            self.before_submit()
        receipt = {'admission_id': 'adm-' + submission_id, 'status': 'queued',
                   'ref': {'profile_id': target['profile'], 'session_id': target['session']},
                   'outcome': None}
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO inputs VALUES (?,?)',
                       (submission_id, json.dumps(receipt)))
        if self.lost_ack:
            raise TimeoutError('accepted, acknowledgement deliberately lost')
        return receipt

    def receipt(self, target, admission_id):
        with self.db() as db:
            row = db.execute('SELECT body FROM inputs WHERE json_extract(body,\'$.admission_id\')=?',
                             (admission_id,)).fetchone()
        return json.loads(row[0]) if row else None

    @property
    def count(self):
        with self.db() as db:
            return db.execute('SELECT COUNT(*) FROM inputs').fetchone()[0]


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ck-recovery-test-', dir=os.environ['TMPDIR'])
        self.root = Path(self.tmp.name)
        self.state = self.root / 'project-state.json'
        self.contract = canonical_contract()
        self.contract['journal_path'] = str(self.root / 'execution.sqlite3')
        self.save()
        self.gateway = FakeGateway(self.root / 'mock-gateway.sqlite3')

    def tearDown(self):
        self.tmp.cleanup()

    def save(self):
        self.state.write_text(json.dumps({'product_lead': {'long_task_recovery': self.contract}}))

    def engine(self):
        self.assertTrue((ROOT / 'tools/task_recovery/core.py').is_file(),
                        'Missing isolated recovery engine: no durable safe-resume contract exists yet')
        return importlib.import_module('task_recovery.core').Recovery(
            self.state, self.root / 'execution.sqlite3', clock=lambda: 1000)

    def test_review_R4_new_checkpoint_cannot_reset_same_epoch_resume_limit(self):
        runner = self.engine()
        submitted = runner.tick(self.gateway, observation())
        with runner.db() as db: row = dict(db.execute('SELECT * FROM delivery').fetchone())
        runner.claim(row['submission_id'], row['token'], session=row['owner'], claimant='executor')
        self.contract['checkpoint']['id'] = 'new-checkpoint-same-epoch'
        self.contract['checkpoint']['sha256'] = 'e' * 64
        self.contract['completion'] = {'submission_id': submitted['submission_id'],
                                       'checkpoint_sha256': 'e' * 64}
        self.contract['revision'] += 1; self.save()
        self.assertEqual(runner.finish(row['submission_id'], row['token'], 'executor')['decision'],
                         'CHECKPOINT_RECORDED')
        result = runner.tick(self.gateway, observation())
        self.assertEqual(result['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(result['reason'], 'epoch_resume_budget_used')
        self.assertEqual(self.gateway.count, 1)
        self.contract['epoch'] += 1; self.save()
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'ADMITTED')
        self.assertEqual(self.gateway.count, 2, 'only a new explicit epoch allows another resume')

    def test_H_completed_epoch_is_permanently_retired_even_after_stale_ready_reappears(self):
        runner = self.engine()
        admitted = runner.tick(self.gateway, observation())
        self.assertEqual(admitted['decision'], 'ADMITTED')
        self.contract['state'] = 'COMPLETED'
        self.contract['enabled'] = False
        self.save()
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'COMPLETED')
        # Stale config/late Cron trigger must not resurrect the completed epoch.
        self.contract['state'] = 'READY'
        self.contract['enabled'] = True
        self.save()
        self.assertEqual(self.engine().tick(self.gateway, observation())['decision'], 'REVOKED')
        self.assertEqual(self.gateway.count, 1)

    def test_review_R3_claim_checks_budget_after_admission_and_on_renewal(self):
        runner = self.engine()
        runner.tick(self.gateway, observation())
        with runner.db() as db: row = dict(db.execute('SELECT * FROM delivery').fetchone())
        def claim(): return runner.claim(row['submission_id'], row['token'], session=row['owner'], claimant='executor')
        self.contract['remaining_rounds'] = 0; self.contract['revision'] += 1; self.save()
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(claim()['decision'], 'REVIEW_REQUIRED')
        self.contract['remaining_rounds'] = 1; self.contract['revision'] += 1; self.save()
        self.assertEqual(claim()['decision'], 'CLAIMED')
        self.contract['remaining_rounds'] = 0; self.contract['revision'] += 1; self.save()
        self.assertEqual(claim()['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 1)

    def test_G_round_budget_is_not_quota_and_never_resets_itself(self):
        runner = self.engine()
        self.contract['remaining_rounds'] = 0
        self.save()
        for _ in range(3):
            self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 0)
        core = importlib.import_module('task_recovery.core')
        self.assertTrue(hasattr(core, 'classify_failure'), 'typed failure classification missing')
        self.assertEqual(core.classify_failure({'code': 'max_turns'}), 'REVIEW_REQUIRED')
        self.assertEqual(core.classify_failure({'code': 'usage_limit_reached'}), 'WAITING_QUOTA')
        self.assertEqual(core.classify_failure({'code': 'invalid_grant'}), 'WAITING_AUTH')
        self.assertEqual(core.classify_failure({'message': '429 quota maybe'}), 'REVIEW_REQUIRED')

    def test_review_R1_terminal_seen_in_pre_dispatch_binding_reads_is_also_revoked(self):
        cls = type(self.engine())
        for terminal_state in ['STOPPED', 'COMPLETED']:
            for point in ['first-snapshot', 'prepared', 'second-snapshot']:
                with self.subTest(state=terminal_state, point=point):
                    root = self.root / (terminal_state + point); root.mkdir()
                    c = canonical_contract(); c['journal_path'] = str(root / 'journal.sqlite3')
                    statefile = root / 'state.json'
                    def save(): statefile.write_text(json.dumps({'product_lead': {'long_task_recovery': c}}))
                    def stop(): c['state'] = terminal_state; save()
                    save(); g = FakeGateway(root / 'gateway.sqlite3')
                    r = cls(statefile, root / 'journal.sqlite3', clock=lambda:1000)
                    if point == 'prepared': r.cutpoint = lambda phase: stop() if phase == 'PREPARED' else None
                    else:
                        calls = []
                        def observer():
                            calls.append(1)
                            if len(calls) == (1 if point == 'first-snapshot' else 2): stop()
                        g.on_snapshot = observer
                    self.assertEqual(r.tick(g, observation())['decision'], 'REVIEW_REQUIRED')
                    with r.db() as db:
                        self.assertEqual(db.execute('SELECT COUNT(*) FROM revoked').fetchone()[0], 1)
                    c['state'] = 'READY'; save()
                    self.assertEqual(r.tick(g, observation())['decision'], 'REVOKED')
                    self.assertEqual(g.count, 0)

    def test_review_R1_terminal_signal_survives_process_exit_before_sqlite_reconciliation(self):
        import subprocess
        code = """import os,sys,pathlib,json
sys.path.insert(0,sys.argv[1]+'/tools')
from task_recovery.core import Recovery
root=pathlib.Path(sys.argv[2]);p=root/'project-state.json'
s=json.loads(p.read_text());s['product_lead']['long_task_recovery']['state']='STOPPED';p.write_text(json.dumps(s))
r=Recovery(p,root/'execution.sqlite3',clock=lambda:1000)
r._publish_terminal(r.contract());os._exit(73)
"""
        run = subprocess.run([sys.executable, '-B', '-c', code, str(ROOT), str(self.root)],
                             capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 73, run.stderr)
        self.save()  # Bring back the old READY/WAITING_QUOTA snapshot, not a new epoch.
        self.assertEqual(self.engine().tick(self.gateway, observation())['decision'], 'REVOKED')
        self.assertEqual(self.gateway.count, 0)

    def test_review_R1_terminal_observer_cannot_drop_revoke_when_project_lock_is_busy(self):
        cls = type(self.engine())
        for terminal_state in ['STOPPED', 'COMPLETED']:
            for point in ['snapshot', 'dispatching']:
                with self.subTest(state=terminal_state, point=point):
                    root = self.root / ('busy-' + terminal_state + point); root.mkdir()
                    c = canonical_contract(); c['journal_path'] = str(root / 'journal.sqlite3')
                    statefile = root / 'state.json'
                    def save(): statefile.write_text(json.dumps({'product_lead': {'long_task_recovery': c}}))
                    save(); gateway = FakeGateway(root / 'gateway.sqlite3')
                    holder = cls(statefile, root / 'journal.sqlite3', clock=lambda:1000)
                    observer = cls(statefile, root / 'journal.sqlite3', clock=lambda:1000)
                    observations = []
                    def callback():
                        if observations: return
                        c['state'] = terminal_state; save()
                        observations.append(observer.tick(gateway, observation()))
                        c['state'] = 'READY'; save()
                    if point == 'snapshot': gateway.on_snapshot = callback
                    else: holder.cutpoint = lambda phase: callback() if phase == 'DISPATCHING' else None
                    outcome = holder.tick(gateway, observation())
                    self.assertIn(outcome['decision'], ['REVOKED', 'REVIEW_REQUIRED'])
                    self.assertEqual(observations[0]['decision'], terminal_state)
                    self.assertEqual(gateway.count, 0)
                    self.assertEqual(holder.tick(gateway, observation())['decision'], 'REVOKED')
                    fresh = cls(statefile, root / 'journal.sqlite3', clock=lambda:1000)
                    self.assertEqual(fresh.tick(gateway, observation())['decision'], 'REVOKED')

    def test_review_R1_late_terminal_revoke_persists_for_receipt_and_claim_paths(self):
        cls = type(self.engine())
        for state_name in ['STOPPED', 'COMPLETED']:
            for path_name in ['receipt', 'claim']:
                with self.subTest(state=state_name, path=path_name):
                    root = self.root / (state_name + '-' + path_name)
                    root.mkdir()
                    c = canonical_contract(); c['journal_path'] = str(root / 'journal.sqlite3')
                    statefile = root / 'state.json'
                    def save(): statefile.write_text(json.dumps({'product_lead': {'long_task_recovery': c}}))
                    save(); g = FakeGateway(root / 'gateway.sqlite3')
                    r = cls(statefile, root / 'journal.sqlite3', clock=lambda: 1000)
                    def terminal(): c['state'] = state_name; save()
                    if path_name == 'receipt':
                        g.before_submit = terminal
                    admitted = r.tick(g, observation())
                    with r.db() as db: row = dict(db.execute('SELECT * FROM delivery').fetchone())
                    if path_name == 'claim':
                        terminal()
                        self.assertEqual(r.claim(row['submission_id'], row['token'], session=row['owner'],
                                                 claimant='executor')['decision'], state_name)
                    else:
                        self.assertEqual(admitted['decision'], state_name)
                    with r.db() as db:
                        self.assertEqual(db.execute('SELECT COUNT(*) FROM revoked').fetchone()[0], 1)
                    c['state'] = 'READY'; save()
                    self.assertEqual(r.tick(g, observation())['decision'], 'REVOKED')
                    self.assertNotEqual(r.claim(row['submission_id'], row['token'], session=row['owner'],
                                               claimant='executor')['decision'], 'CLAIMED')

    def test_F_state_changes_during_snapshot_or_late_ack_never_grant_permission(self):
        runner = self.engine()
        def stop():
            self.contract['state'] = 'STOPPED'
            self.save()
        self.gateway.on_snapshot = stop
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 0)
        self.gateway.on_snapshot = None
        self.contract['state'] = 'READY'
        self.contract['epoch'] = 2
        self.save()
        self.gateway.before_submit = stop
        result = runner.tick(self.gateway, observation())
        self.assertEqual(result['decision'], 'STOPPED')
        self.assertEqual(self.gateway.count, 1, 'late receipt is retained but never a writer grant')
        with runner.db() as db:
            row = dict(db.execute('SELECT * FROM delivery').fetchone())
        self.assertEqual(runner.claim(row['submission_id'], row['token'],
                                     session=row['owner'], claimant='late-executor')['decision'], 'STOPPED')

    def test_F_gateway_became_busy_after_prepare_blocks_dispatch_without_replay(self):
        runner = self.engine(); calls = []
        def observe():
            calls.append(1)
            if len(calls) == 2: self.gateway.busy = True
        self.gateway.on_snapshot = observe
        result = runner.tick(self.gateway, observation())
        self.assertEqual(result['decision'], 'BUSY')
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.gateway.count, 0)
        with runner.db() as db:
            self.assertEqual(db.execute('SELECT phase FROM delivery').fetchone()[0], 'PREPARED')

    def test_F_invalid_contract_unknown_auth_and_bad_gateway_never_dispatch(self):
        runner = self.engine()
        self.contract['enabled'] = 'yes'
        self.save()
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.contract['enabled'] = True
        self.save()
        q = observation()
        q['entries'][1]['auth'] = 'DEAD'
        self.assertEqual(runner.tick(self.gateway, q)['decision'], 'WAITING_AUTH')
        self.gateway.approval = True
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'WAITING_AUTH')
        self.gateway.approval = False
        old_snapshot = self.gateway.snapshot
        def wrong(target):
            snap = old_snapshot(target)
            snap['target'] = dict(target, session='local-other-session')
            return snap
        self.gateway.snapshot = wrong
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 0)

    def test_F_stop_gui_auth_review_budget_and_forbidden_effects_never_resume(self):
        for blocked in ['STOPPED', 'COMPLETED', 'WAITING_GUI', 'WAITING_AUTH', 'REVIEW_REQUIRED', 'RUNNING']:
            with self.subTest(state=blocked):
                self.contract['state'] = blocked
                self.save()
                self.assertEqual(self.engine().tick(self.gateway, observation())['decision'], blocked)
                self.assertEqual(self.gateway.count, 0)
        self.contract['state'] = 'READY'
        self.contract['action'] = 'PUBLISH'
        self.save()
        self.assertEqual(self.engine().tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.contract['action'] = 'CONTINUE_SAFE_OFFLINE'
        self.contract['pending_effects'] = ['unacknowledged-write']
        self.save()
        self.assertEqual(self.engine().tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 0)

    def test_E_only_one_fenced_claimant_and_stop_invalidates_even_a_valid_token(self):
        runner = self.engine()
        started = runner.tick(self.gateway, observation())
        with runner.db() as db:
            row = dict(db.execute('SELECT * FROM delivery').fetchone())
        self.assertTrue(hasattr(runner, 'claim'), 'no lease claim/fencing entry implemented')
        kwargs = {'session': self.contract['target']['session'], 'claimant': 'synthetic-executor-1'}
        self.assertEqual(runner.claim(started['submission_id'], 'wrong-token', **kwargs)['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(runner.claim(started['submission_id'], row['token'], **kwargs)['decision'], 'CLAIMED')
        kwargs['claimant'] = 'synthetic-executor-2'
        self.assertEqual(runner.claim(started['submission_id'], row['token'], **kwargs)['decision'], 'BUSY')
        self.contract['state'] = 'STOPPED'
        self.save()
        kwargs['claimant'] = 'synthetic-executor-1'
        self.assertEqual(runner.claim(started['submission_id'], row['token'], **kwargs)['decision'], 'STOPPED')
        self.assertEqual(self.gateway.count, 1)

    def test_E_canonical_pins_one_journal_and_cannot_be_bypassed_by_another_path(self):
        runner = self.engine()
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'ADMITTED')
        other = type(runner)(self.state, self.root / 'different-journal.sqlite3', clock=lambda: 1000)
        self.assertEqual(other.tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 1)

    def test_F_validation_survives_optimized_python(self):
        import subprocess
        self.contract['enabled'] = 'truthy-not-a-bool'
        self.save()
        code = """import sys,pathlib,json
sys.path[:0]=[sys.argv[1]+'/tools',sys.argv[1]+'/tests']
from task_recovery.core import Recovery
from test_long_task_recovery import FakeGateway,observation
r=pathlib.Path(sys.argv[2]);print(json.dumps(Recovery(r/'project-state.json',r/'execution.sqlite3',clock=lambda:1000).tick(FakeGateway(r/'mock-gateway.sqlite3'),observation())))
"""
        run = subprocess.run([sys.executable, '-O', '-B', '-c', code, str(ROOT), str(self.root)],
                             capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 0)

    def test_E_concurrent_ticks_and_changed_epoch_never_create_second_writer(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.engine().tick(self.gateway, observation()), range(12)))
        self.assertEqual(sum(r['decision'] == 'ADMITTED' for r in results), 1)
        self.assertTrue(all(r['decision'] in {'ADMITTED', 'IN_FLIGHT', 'BUSY'} for r in results))
        self.assertEqual(self.gateway.count, 1)
        self.contract['epoch'] = 2
        self.save()
        result = self.engine().tick(self.gateway, observation())
        self.assertEqual(result['decision'], 'REVIEW_REQUIRED', 'expired time/new epoch is not writer release')
        self.assertEqual(self.gateway.count, 1)

    def test_D_lease_expiry_does_not_prove_completion_or_allow_second_owner(self):
        runner = self.engine()
        submitted = runner.tick(self.gateway, observation())
        with runner.db() as db:
            row = dict(db.execute('SELECT * FROM delivery').fetchone())
        runner.clock = lambda: 5000
        self.assertEqual(runner.claim(submitted['submission_id'], row['token'], session=row['owner'],
                                     claimant='late-owner')['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(runner.tick(self.gateway, observation(now=5000))['decision'], 'IN_FLIGHT')
        self.assertEqual(self.gateway.count, 1)

    def test_D_durable_lead_checkpoint_required_before_releasing_project_lease(self):
        runner = self.engine()
        submitted = runner.tick(self.gateway, observation())
        with runner.db() as db:
            row = dict(db.execute('SELECT * FROM delivery').fetchone())
        runner.claim(submitted['submission_id'], row['token'], session=row['owner'], claimant='executor-1')
        self.assertTrue(hasattr(runner, 'finish'), 'durable checkpoint settlement missing')
        self.assertEqual(runner.finish(submitted['submission_id'], row['token'], 'executor-1')['decision'],
                         'REVIEW_REQUIRED')
        self.contract['completion'] = {'submission_id': submitted['submission_id'],
                                       'checkpoint_sha256': 'd' * 64}
        self.contract['checkpoint']['id'] = 'ckpt-2'
        self.contract['checkpoint']['sha256'] = 'd' * 64
        self.contract['revision'] += 1
        self.save()
        self.assertEqual(runner.finish(submitted['submission_id'], row['token'], 'executor-1')['decision'],
                         'CHECKPOINT_RECORDED')
        self.contract['epoch'] = 2
        self.save()
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'ADMITTED')
        self.assertEqual(self.gateway.count, 2, 'new explicit epoch/checkpoint permits a new slice,not replay')

    def test_D_real_process_death_preserves_journal_and_never_replays_unknown_dispatch(self):
        import subprocess
        program = """import json,os,pathlib,sys
sys.path[:0]=[sys.argv[1]+'/tools',sys.argv[1]+'/tests']
from test_long_task_recovery import FakeGateway,observation
from task_recovery.core import Recovery
root=pathlib.Path(sys.argv[2]);mode=sys.argv[3]
g=FakeGateway(root/'mock.sqlite3');r=Recovery(root/'state.json',root/'journal.sqlite3',clock=lambda:1000)
if mode=='ACCEPTED':
 old=g.submit
 def submit(*args):
  old(*args);os._exit(73)
 g.submit=submit
else:
 r.cutpoint=lambda phase:os._exit(73) if phase==mode else None
r.tick(g,observation())
"""
        for phase in ['PREPARED', 'DISPATCHING', 'ACCEPTED']:
            with self.subTest(phase=phase):
                root = self.root / phase
                root.mkdir()
                child_state = json.loads(self.state.read_text())
                child_state['product_lead']['long_task_recovery']['journal_path'] = str(root / 'journal.sqlite3')
                (root / 'state.json').write_text(json.dumps(child_state))
                run = subprocess.run([sys.executable, '-B', '-c', program, str(ROOT), str(root), phase],
                                     capture_output=True, text=True, timeout=15)
                self.assertEqual(run.returncode, 73, run.stderr)
                cls = importlib.import_module('task_recovery.core').Recovery
                runner = cls(root / 'state.json', root / 'journal.sqlite3', clock=lambda: 1000)
                gateway = FakeGateway(root / 'mock.sqlite3')
                decision = runner.tick(gateway, observation())['decision']
                self.assertEqual(decision, 'ADMITTED' if phase == 'PREPARED' else 'REVIEW_REQUIRED')
                self.assertEqual(gateway.count, 0 if phase == 'DISPATCHING' else 1)

    def test_E_real_concurrent_processes_share_one_project_reservation(self):
        import subprocess
        program = """import json,pathlib,sys
sys.path[:0]=[sys.argv[1]+'/tools',sys.argv[1]+'/tests']
from test_long_task_recovery import FakeGateway,observation
from task_recovery.core import Recovery
root=pathlib.Path(sys.argv[2]);g=FakeGateway(root/'mock-gateway.sqlite3')
r=Recovery(root/'project-state.json',root/'execution.sqlite3',clock=lambda:1000)
print(json.dumps(r.tick(g,observation())))
"""
        children = [subprocess.Popen([sys.executable, '-B', '-c', program, str(ROOT), str(self.root)],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(6)]
        results = []
        try:
            for child in children:
                out, err = child.communicate(timeout=15)
                self.assertEqual(child.returncode, 0, err)
                results.append(json.loads(out))
        finally:
            for child in children:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=5)
        self.assertEqual(sum(r['decision'] == 'ADMITTED' for r in results), 1)
        self.assertEqual(self.gateway.count, 1)

    def test_D_prepared_crash_restarts_safely_but_dispatching_crash_is_ambiguous(self):
        runner = self.engine()
        self.assertTrue(hasattr(runner, 'cutpoint'), 'durable pre-dispatch phase missing')
        def crash(phase):
            if phase == 'PREPARED':
                raise SystemExit(73)
        runner.cutpoint = crash
        with self.assertRaises(SystemExit):
            runner.tick(self.gateway, observation())
        self.assertEqual(self.gateway.count, 0)
        self.assertEqual(self.engine().tick(self.gateway, observation())['decision'], 'ADMITTED')
        self.assertEqual(self.gateway.count, 1)

    def test_review_R2_unknown_ack_never_adopts_an_unrelated_same_session_receipt(self):
        runner = self.engine(); self.gateway.lost_ack = True
        result = runner.tick(self.gateway, observation())
        receipt = {'admission_id': 'OTHER-UNRELATED-ADMISSION', 'status': 'queued',
                   'ref': {'profile_id': 'default', 'session_id': self.contract['target']['session']}}
        self.assertEqual(runner.reconcile(result['submission_id'], receipt)['decision'], 'REVIEW_REQUIRED')
        with runner.db() as db:
            row = dict(db.execute('SELECT * FROM delivery').fetchone())
        self.assertIsNone(row['admission_id'], 'an unbound callback must not poison the journal')
        self.assertEqual(runner.claim(row['submission_id'], row['token'], session=row['owner'],
                                     claimant='unproven-executor')['decision'], 'REVIEW_REQUIRED')

    def test_D_lost_ack_and_restart_block_blind_replay_and_unbound_adoption(self):
        runner = self.engine()
        self.gateway.lost_ack = True
        result = runner.tick(self.gateway, observation())
        self.assertEqual(result['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 1)
        restarted = self.engine()
        self.assertEqual(restarted.tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 1, 'unknown ACK is never a new submit')
        with self.gateway.db() as db:
            receipt = json.loads(db.execute('SELECT body FROM inputs').fetchone()[0])
        self.assertEqual(restarted.reconcile(result['submission_id'], receipt)['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(restarted.tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        receipt.update(status='terminal', outcome='completed')
        with self.gateway.db() as db:
            db.execute('UPDATE inputs SET body=?', (json.dumps(receipt),))
        self.assertEqual(self.engine().tick(self.gateway, observation())['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 1, 'terminal turn without Lead checkpoint is not new work')

    def test_C_pool_gate_is_mandatory_for_positive_gate_and_does_not_fallback(self):
        runner = self.engine()
        class BlockedPool:
            def __init__(self): self.calls = []
            def select_id(self, model):
                self.calls.append(model)
                return None
        gate = BlockedPool()
        runner.pool_gate = gate
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'WAITING_QUOTA')
        self.assertEqual(gate.calls, ['gpt-6.1-sol'])
        self.assertEqual(self.gateway.count, 0)

    def test_E_claimed_phase_survives_receipt_poll_and_payload_is_durable(self):
        runner = self.engine()
        admitted = runner.tick(self.gateway, observation())
        with runner.db() as db:
            row = dict(db.execute('SELECT * FROM delivery').fetchone())
        self.assertIn('payload', row, 'exact admitted payload must survive code/process restart')
        self.assertIn(row['token'], row['payload'])
        self.assertEqual(runner.claim(admitted['submission_id'], row['token'], session=row['owner'],
                                     claimant='executor-1')['decision'], 'CLAIMED')
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'IN_FLIGHT')
        with runner.db() as db:
            self.assertEqual(db.execute('SELECT phase FROM delivery').fetchone()[0], 'CLAIMED')

    def test_C_exact_model_cooldowns_never_pollute_siblings_or_clear_real_limits(self):
        runner = self.engine()
        quotas = observation()
        quotas['entries'][1]['model_cooldowns'] = {'gpt-5.5': 9999, 'gpt-6.1-sol': 900}
        before = copy.deepcopy(quotas)
        self.assertEqual(runner.tick(self.gateway, quotas)['decision'], 'ADMITTED')
        self.assertEqual(quotas, before, 'must not erase old meaningful model benches')
        # Distinct epoch in a distinct temporary root: same-model and account limits stay blocked.
        self.contract['epoch'] = 2
        self.save()
        quotas['entries'][1]['model_cooldowns']['gpt-6.1-sol'] = 9999
        self.assertEqual(runner.tick(self.gateway, quotas)['decision'], 'WAITING_QUOTA')
        self.assertEqual(self.gateway.count, 1)
        quotas['model'] = 'unapproved-alias'
        self.assertEqual(runner.tick(self.gateway, quotas)['decision'], 'WAITING_QUOTA')

    def test_B_waits_for_fresh_quota_confirmation_not_just_elapsed_reset(self):
        runner = self.engine()
        blocked = observation(primary=False, secondary=False)
        self.assertEqual(runner.tick(self.gateway, blocked)['decision'], 'WAITING_QUOTA')
        self.assertEqual(self.gateway.count, 0)
        stale = observation(now=1)
        self.assertEqual(runner.tick(self.gateway, stale)['decision'], 'WAITING_QUOTA')
        self.assertEqual(self.gateway.count, 0, 'stale healthy sample cannot prove reset')
        recovered = runner.tick(self.gateway, observation())
        self.assertEqual(recovered['decision'], 'ADMITTED')
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'IN_FLIGHT')
        self.assertEqual(self.gateway.count, 1)

    def test_A_conflicting_duplicate_account_or_nonfinite_quota_evidence_is_unknown(self):
        runner = self.engine()
        q = observation()
        q['entries'][1]['account'] = q['entries'][0]['account']
        self.assertEqual(runner.tick(self.gateway, q)['decision'], 'REVIEW_REQUIRED')
        q = observation(); q['observed_at'] = float('nan')
        self.assertEqual(runner.tick(self.gateway, q)['decision'], 'REVIEW_REQUIRED')
        self.assertEqual(self.gateway.count, 0)

    def test_A_primary_exhausted_backup_continues_same_logical_session_once(self):
        runner = self.engine()
        before = self.state.read_bytes()
        result = runner.tick(self.gateway, observation())
        self.assertEqual(result['decision'], 'ADMITTED')
        self.assertEqual(result['credential_id'], 'mock-B')
        self.assertEqual(self.gateway.count, 1)
        self.assertEqual(runner.tick(self.gateway, observation())['decision'], 'IN_FLIGHT')
        self.assertEqual(self.gateway.count, 1)
        self.assertEqual(self.state.read_bytes(), before, 'cron must not replace Lead task authority')
        self.assertEqual(result['target']['session'], 'local-synthetic-lead2')


if __name__ == '__main__':
    unittest.main(verbosity=2)
