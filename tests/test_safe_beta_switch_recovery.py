"""Synthetic filesystem tests only; codesign is explicitly stubbed."""
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
QA = REPO / 'dist/switch-recovery-qa'
SPEC = importlib.util.spec_from_file_location('safe_beta_switch', REPO / 'tools/safe_beta_switch.py')
switch = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = switch
SPEC.loader.exec_module(switch)


def signature_stub(app):
    """No real codesign acceptance is claimed for synthetic Apps."""
    if not (app / 'Contents/payload').is_file():
        raise RuntimeError('fake signature invalid')


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QA.mkdir(parents=True, exist_ok=True, mode=0o700)
        QA.chmod(0o700)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=QA, prefix='synthetic-')
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / 'Beta'
        (self.root / 'data').mkdir(parents=True, mode=0o700)
        (self.root / 'config.json').write_text('{}')
        for p in (self.base / '.Beta.channel.lock', self.root / 'data/.native-application.lock',
                  self.root / 'data/.workbench-writer.lock'):
            p.write_bytes(b''); p.chmod(0o600)
        self.db = sqlite3.connect(self.root / 'data/workbench.sqlite3')
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA wal_autocheckpoint=0')
        self.db.execute('CREATE TABLE notes(value TEXT)')
        self.db.execute("INSERT INTO notes VALUES('synthetic personal note')")
        self.db.execute('PRAGMA user_version=1'); self.db.commit()
        self.prep = self.base / 'outputs'
        self.target = self.base / 'Applications/CampusKeep Beta.app'
        self.old = self.prep / 'private/rollback/CampusKeep Beta.app'
        self.new = self.prep / 'private/candidate/CampusKeep Beta.app'
        for app, payload in ((self.old, 'old'), (self.new, 'new'), (self.target, 'old')):
            (app / 'Contents').mkdir(parents=True, mode=0o700)
            (app / 'Contents/payload').write_text(payload)
        self.identity = {'candidate_tree_sha256': switch.fingerprint(self.new),
                         'old_tree_sha256': switch.fingerprint(self.old), 'product_commit': 'synthetic'}
        (self.prep / 'switch-identity.json').write_text(json.dumps(self.identity))
        self.ctx = switch.Context(self.prep, self.root, self.target, signature_stub)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def child(self, event, operation='switch', run=None, optimized=False, probe='crash'):
        program = '''
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_safe_beta_switch_recovery import switch, signature_stub
base=Path(sys.argv[2]); event=sys.argv[3]; operation=sys.argv[4]; run=sys.argv[5]; probe=sys.argv[6]
ctx=switch.Context(base/'outputs',base/'Beta',base/'Applications/CampusKeep Beta.app',signature_stub)
def fault(name):
    if name==event:
        os._exit(77)
if probe=='crash':
    if operation=='switch': switch.switch(ctx,apply=True,offline=True,fault=fault)
    else: switch.recover(ctx,Path(run),apply=True,offline=True,fault=fault)
    sys.exit(9)
life=switch.lifecycle()
if probe=='counts':
    real=life._counts
    def wrong(path):
        result=real(path)
        if Path(path).is_relative_to(ctx.root): result['user_version']=999
        return result
    life._counts=wrong
elif probe=='source':
    real=life.backup
    def changed(*args,**kwargs):
        result=real(*args,**kwargs)
        (ctx.root/'preferences.txt').write_text('injected synthetic mutation')
        return result
    life.backup=changed
try:
    with switch.lease(ctx.root): switch.backup_locked(ctx.root,base/('probe-'+probe))
except RuntimeError as e:
    print(str(e));sys.exit(0)
sys.exit(10)
'''
        args = [sys.executable, '-B'] + (['-O'] if optimized else [])
        args += ['-c', program, str(REPO / 'tests'), str(self.base), event, operation, str(run or ''), probe]
        result = subprocess.run(args, capture_output=True, text=True, timeout=15)
        with (QA / 'child-boundaries.log').open('a') as log:
            log.write(json.dumps({'event': event, 'operation': operation, 'optimized': optimized,
                                  'probe': probe, 'exit': result.returncode,
                                  'stdout': result.stdout, 'stderr': result.stderr}) + '\n')
        return result

    def only_run(self):
        runs = list((self.prep / 'private/switch-runs').iterdir())
        self.assertEqual(len(runs), 1)
        return runs[0]

    def test_switch_missing_receipt_recovery_and_repeat(self):
        before = switch.tree(self.root)
        result = switch.switch(self.ctx, apply=True, offline=True)
        run = Path(result['run'])
        self.assertEqual(switch.fingerprint(self.target), self.identity['candidate_tree_sha256'])
        (run / 'receipt.json').unlink()
        self.assertEqual(switch.recover_plan(self.ctx, run)['state'], 'new_active')
        switch.recover(self.ctx, run, apply=True, offline=True)
        self.assertEqual(switch.fingerprint(self.target), self.identity['old_tree_sha256'])
        self.assertEqual(switch.recover_plan(self.ctx, run)['state'], 'restored')
        switch.recover(self.ctx, run, apply=True, offline=True)
        self.assertEqual(before, switch.tree(self.root))

    def test_crash_boundaries_without_receipt(self):
        events = [
            'journal:prepared:temp_fsynced', 'journal:prepared:replaced', 'journal:prepared:durable',
            'switch:old:before', 'switch:old:renamed', 'switch:old:durable',
            'journal:old_moved:temp_fsynced', 'journal:old_moved:replaced', 'journal:old_moved:durable',
            'switch:new:before', 'switch:new:renamed', 'switch:new:durable',
            'journal:new_active:temp_fsynced', 'journal:new_active:replaced', 'journal:new_active:durable',
            'receipt:temp_fsynced', 'receipt:replaced', 'receipt:durable']
        for event in events:
            with self.subTest(event=event):
                # Each boundary gets a fresh synthetic filesystem and live WAL.
                case = RecoveryTests('test_switch_missing_receipt_recovery_and_repeat')
                case.setUp()
                try:
                    before = switch.tree(case.root)
                    child = case.child(event)
                    self.assertEqual(child.returncode, 77, child.stderr)
                    run = case.only_run()
                    if event == 'journal:prepared:temp_fsynced':
                        with self.assertRaises(RuntimeError): switch.recover_plan(case.ctx, run)
                        self.assertEqual(switch.fingerprint(case.target), case.identity['old_tree_sha256'])
                        continue
                    # A missing or truncated receipt must never be consulted.
                    (run / 'receipt.json').write_text('{truncated')
                    state = switch.recover_plan(case.ctx, run)['state']
                    self.assertIn(state, ('old_target', 'old_moved', 'new_active'))
                    switch.recover(case.ctx, run, apply=True, offline=True)
                    self.assertEqual(switch.fingerprint(case.target), case.identity['old_tree_sha256'])
                    switch.recover(case.ctx, run, apply=True, offline=True)
                    self.assertEqual(before, switch.tree(case.root))
                finally:
                    case.tearDown()

    def test_recovery_crash_boundaries(self):
        events = ['journal:recovery_ready:temp_fsynced', 'journal:recovery_ready:replaced',
                  'journal:recovery_ready:durable', 'recover:new:before', 'recover:new:renamed',
                  'recover:new:durable', 'journal:new_retained:temp_fsynced',
                  'journal:new_retained:replaced', 'journal:new_retained:durable',
                  'recover:old:before', 'recover:old:renamed', 'recover:old:durable',
                  'journal:old_restored:temp_fsynced', 'journal:old_restored:replaced',
                  'journal:old_restored:durable', 'recovery_receipt:temp_fsynced',
                  'recovery_receipt:replaced', 'recovery_receipt:durable']
        for event in events:
            with self.subTest(event=event):
                case = RecoveryTests('test_switch_missing_receipt_recovery_and_repeat'); case.setUp()
                try:
                    run = Path(switch.switch(case.ctx, apply=True, offline=True)['run'])
                    self.assertEqual(case.child(event, 'recover', run).returncode, 77)
                    self.assertIn(switch.recover_plan(case.ctx, run)['state'],
                                  ('new_active', 'new_retained', 'restored'))
                    switch.recover(case.ctx, run, apply=True, offline=True)
                    switch.recover(case.ctx, run, apply=True, offline=True)
                    self.assertEqual(switch.fingerprint(case.target), case.identity['old_tree_sha256'])
                    journal = json.loads((run / 'journal.json').read_text())
                    self.assertEqual(switch.fingerprint(Path(journal['paths']['failed_new'])),
                                     case.identity['candidate_tree_sha256'])
                finally:
                    case.tearDown()

    def test_readonly_plans_and_import(self):
        before = switch.tree(self.base)
        switch.plan(self.ctx)
        self.assertEqual(before, switch.tree(self.base))
        run = Path(switch.switch(self.ctx, apply=True, offline=True)['run'])
        before = switch.tree(self.base)
        switch.recover_plan(self.ctx, run)
        self.assertEqual(before, switch.tree(self.base))
        program = '''
import importlib.util,sys
def audit(event,args):
    if event in ('os.mkdir','sqlite3.connect') or (event=='open' and ('CampusKeep' in str(args[0]) or 'config.json' in str(args[0]))):
        raise RuntimeError('unexpected import side effect:'+event)
sys.addaudithook(audit)
s=importlib.util.spec_from_file_location('import_probe',sys.argv[1])
m=importlib.util.module_from_spec(s);sys.modules[s.name]=m;s.loader.exec_module(m)
'''
        child = subprocess.run([sys.executable, '-B', '-c', program, str(REPO / 'tools/safe_beta_switch.py')],
                               capture_output=True, text=True, timeout=15)
        self.assertEqual(child.returncode, 0, child.stderr)

    def test_frozen_nonempty_wal_is_real_sqlite(self):
        wal = Path(str(self.root / 'data/workbench.sqlite3') + '-wal')
        self.assertGreater(wal.stat().st_size, 0)
        before = switch.tree(self.root)
        with switch.lease(self.root): result = switch.backup_locked(self.root, self.base / 'wal-snapshot')
        self.assertEqual(before, switch.tree(self.root))
        db = sqlite3.connect(Path(result['snapshot']) / 'data/workbench.sqlite3')
        try:
            self.assertEqual(db.execute('SELECT value FROM notes').fetchall(), [('synthetic personal note',)])
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone(), ('ok',))
        finally: db.close()

    def test_optimized_backup_guards(self):
        for probe, expected in (('counts', 'database consistency mismatch'), ('source', 'source changed')):
            with self.subTest(probe=probe):
                child = self.child('', optimized=True, probe=probe)
                self.assertEqual(child.returncode, 0, child.stderr)
                self.assertIn(expected, child.stdout)

    def test_offline_and_future_schema_refusal(self):
        with self.assertRaises(RuntimeError): switch.switch(self.ctx, apply=True)
        run = Path(switch.switch(self.ctx, apply=True, offline=True)['run'])
        with self.assertRaises(RuntimeError): switch.recover(self.ctx, run, apply=True)
        self.db.execute('PRAGMA user_version=2'); self.db.commit()
        before = switch.tree(self.root)
        with self.assertRaisesRegex(RuntimeError, 'future schema'):
            switch.recover(self.ctx, run, apply=True, offline=True)
        self.assertEqual(switch.fingerprint(self.target), self.identity['candidate_tree_sha256'])
        self.assertEqual(before, switch.tree(self.root))

    def test_all_three_held_locks_refuse_before_writes(self):
        for lock in (self.base / '.Beta.channel.lock', self.root / 'data/.native-application.lock',
                     self.root / 'data/.workbench-writer.lock'):
            with self.subTest(lock=lock.name):
                import fcntl
                with lock.open('rb') as handle:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    before = switch.tree(self.base)
                    with self.assertRaisesRegex(RuntimeError, 'busy'):
                        switch.switch(self.ctx, apply=True, offline=True)
                    self.assertEqual(before, switch.tree(self.base))

    def test_invalid_journal_paths_identity_symlinks_and_ambiguity(self):
        run = Path(switch.switch(self.ctx, apply=True, offline=True)['run'])
        journal_path = run / 'journal.json'
        original = journal_path.read_bytes()
        journal = json.loads(original)
        journal['paths']['target'] = str(self.base / 'escaped.app')
        journal_path.write_text(json.dumps(journal))
        with self.assertRaisesRegex(RuntimeError, 'journal'): switch.recover_plan(self.ctx, run)
        journal_path.write_bytes(original)
        payload = self.target / 'Contents/payload'
        payload.write_text('unknown mixed candidate')
        with self.assertRaisesRegex(RuntimeError, 'fingerprint'): switch.recover_plan(self.ctx, run)
        payload.write_text('new')
        previous = Path(json.loads(original)['paths']['previous'])
        previous.rename(run / 'retained-old')
        previous.symlink_to(run / 'retained-old', target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, 'symlink'): switch.recover_plan(self.ctx, run)
        previous.unlink(); (run / 'retained-old').rename(previous)
        import shutil
        shutil.copytree(self.new, Path(json.loads(original)['paths']['failed_new']))
        with self.assertRaisesRegex(RuntimeError, 'ambiguous'): switch.recover_plan(self.ctx, run)
        journal_path.write_text('{')
        with self.assertRaises((ValueError, RuntimeError)): switch.recover_plan(self.ctx, run)
        journal_path.unlink()
        with self.assertRaises(RuntimeError): switch.recover_plan(self.ctx, run)

    def test_backup_hash_and_nonowned_refusal(self):
        run = Path(switch.switch(self.ctx, apply=True, offline=True)['run'])
        manifest = run / 'formal-data-backup/MANIFEST.json'
        manifest.write_text(manifest.read_text() + ' ')
        with self.assertRaisesRegex(RuntimeError, 'backup hash'): switch.recover_plan(self.ctx, run)
        real = Path.lstat
        def wrong_owner(path, *args, **kwargs):
            s = real(path, *args, **kwargs)
            if path == self.target:
                values = list(s); values[4] = os.getuid() + 10001
                return os.stat_result(values)
            return s
        with mock.patch.object(Path, 'lstat', wrong_owner):
            with self.assertRaisesRegex(RuntimeError, 'non-owned'): switch.fingerprint(self.target)

    def test_formal_context_existing_channel_install_api(self):
        develop = importlib.import_module('tools.develop')
        with mock.patch.object(develop, 'channel_root', return_value=self.root) as root_api, \
             mock.patch.object(develop, 'channel_config', return_value={'name': 'CampusKeep Beta'}) as config_api, \
             mock.patch.object(develop, 'user_home', return_value=self.base):
            resolved = switch.formal_context(self.prep)
        self.assertEqual(resolved.preparation, self.prep)
        self.assertEqual(resolved.root, self.root)
        self.assertEqual(resolved.target, self.target)
        self.assertIs(resolved.verify, switch.codesign)
        root_api.assert_called_once_with('beta')
        config_api.assert_called_once_with('beta')

    def test_cli_plan_real_adapter_is_read_only(self):
        develop = importlib.import_module('tools.develop')
        import contextlib, io
        before = switch.tree(self.base)
        def verify_command(argv, **kwargs):
            self.assertEqual(argv[:4], ['/usr/bin/codesign', '--verify', '--deep', '--strict'])
            signature_stub(Path(argv[-1]))
            return subprocess.CompletedProcess(argv, 0)
        with mock.patch.object(develop, 'channel_root', return_value=self.root), \
             mock.patch.object(develop, 'channel_config', return_value={'name': 'CampusKeep Beta'}), \
             mock.patch.object(develop, 'user_home', return_value=self.base), \
             mock.patch.object(switch.subprocess, 'run', side_effect=verify_command), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            result = switch.main(['plan', '--preparation', str(self.prep)])
        self.assertEqual(result, 0)
        self.assertFalse(json.loads(output.getvalue())['applied'])
        self.assertEqual(before, switch.tree(self.base))

    def test_formal_cli_fail_closed_without_preparation_or_path_api(self):
        tool = REPO / 'tools/safe_beta_switch.py'
        child = subprocess.run([sys.executable, '-B', str(tool)], capture_output=True, text=True, timeout=15)
        self.assertNotEqual(child.returncode, 0)
        self.assertIn('--preparation', child.stderr)
        develop = importlib.import_module('tools.develop')
        with mock.patch.object(develop, 'channel_root', None):
            with self.assertRaisesRegex(RuntimeError, 'source-owner path API'):
                switch.formal_context(self.prep)

    def test_reject_overlapping_roots(self):
        # Even injected contexts cannot put preparation artifacts in the data root.
        ctx = switch.Context(self.root, self.root, self.target, signature_stub)
        with self.assertRaisesRegex(RuntimeError, 'overlap'):
            switch.plan(ctx)

    def test_signature_verification_cannot_hide_changed_bytes(self):
        def mutating_signature(app):
            signature_stub(app)
            (app / 'Contents/payload').write_text('changed during signature verification')
        ctx = switch.Context(self.prep, self.root, self.target, mutating_signature)
        with self.assertRaisesRegex(RuntimeError, 'fingerprint'):
            switch.seal(ctx, self.target, self.identity['old_tree_sha256'])

    def test_unknown_journal_history_is_rejected(self):
        run = Path(switch.switch(self.ctx, apply=True, offline=True)['run'])
        path = run / 'journal.json'; journal = json.loads(path.read_text())
        journal['history'].append('unknown-phase')
        path.write_text(json.dumps(journal))
        with self.assertRaisesRegex(RuntimeError, 'journal'):
            switch.recover_plan(self.ctx, run)

    def test_receipt_io_failure_keeps_recoverable_new_and_old(self):
        replace = os.replace
        def fail_receipt(source, dest):
            if Path(dest).name == 'receipt.json':
                raise OSError('synthetic receipt write failure')
            return replace(source, dest)
        with mock.patch.object(switch.os, 'replace', fail_receipt):
            with self.assertRaisesRegex(OSError, 'receipt write failure'):
                switch.switch(self.ctx, apply=True, offline=True)
        run = self.only_run()
        self.assertFalse((run / 'receipt.json').exists())
        self.assertEqual(switch.recover_plan(self.ctx, run)['state'], 'new_active')
        journal = json.loads((run / 'journal.json').read_text())
        self.assertEqual(switch.fingerprint(Path(journal['paths']['previous'])), self.identity['old_tree_sha256'])
        switch.recover(self.ctx, run, apply=True, offline=True)

    def test_locks_held_through_backup_and_each_persistence_boundary(self):
        import fcntl
        boundaries = []
        def check_locks(event):
            for path in (self.base / '.Beta.channel.lock', self.root / 'data/.native-application.lock',
                         self.root / 'data/.workbench-writer.lock'):
                with path.open('rb') as handle:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            boundaries.append(event)
        original_backup = switch.backup_locked
        def checked_backup(*args):
            check_locks('backup')
            return original_backup(*args)
        with mock.patch.object(switch, 'backup_locked', checked_backup):
            run = Path(switch.switch(self.ctx, apply=True, offline=True, fault=check_locks)['run'])
            switch.recover(self.ctx, run, apply=True, offline=True, fault=check_locks)
        self.assertIn('switch:old:renamed', boundaries)
        self.assertIn('recover:old:renamed', boundaries)

    def test_old_move_recovery_can_itself_crash_without_losing_candidate(self):
        self.assertEqual(self.child('switch:old:renamed').returncode, 77)
        run = self.only_run()
        self.assertEqual(self.child('recover:old:renamed', 'recover', run).returncode, 77)
        self.assertEqual(switch.recover_plan(self.ctx, run)['state'], 'old_target')
        switch.recover(self.ctx, run, apply=True, offline=True)
        journal = json.loads((run / 'journal.json').read_text())
        self.assertEqual(switch.fingerprint(Path(journal['paths']['incoming'])), self.identity['candidate_tree_sha256'])

    def test_missing_locks_and_unsafe_journal_never_create_locks(self):
        lock = self.root / 'data/.native-application.lock'
        lock.unlink()
        before = switch.tree(self.base)
        switch.plan(self.ctx)
        with self.assertRaisesRegex(RuntimeError, 'missing path'):
            switch.switch(self.ctx, apply=True, offline=True)
        self.assertFalse(lock.exists())
        self.assertEqual(before, switch.tree(self.base))
        lock.write_bytes(b''); lock.chmod(0o600)
        run = Path(switch.switch(self.ctx, apply=True, offline=True)['run'])
        journal = run / 'journal.json'
        journal.rename(run / 'journal-retained.json')
        journal.symlink_to(run / 'journal-retained.json')
        with self.assertRaisesRegex(RuntimeError, 'symlink'):
            switch.recover_plan(self.ctx, run)
        journal.unlink(); (run / 'journal-retained.json').rename(journal)
        journal.chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, 'non-private'):
            switch.recover_plan(self.ctx, run)

    def test_seal_and_volume_refusals_preserve_old_app(self):
        def rejected_signature(app):
            raise RuntimeError('synthetic codesign rejection')
        ctx = switch.Context(self.prep, self.root, self.target, rejected_signature)
        before = switch.tree(self.base)
        with self.assertRaisesRegex(RuntimeError, 'codesign'):
            switch.switch(ctx, apply=True, offline=True)
        self.assertEqual(before, switch.tree(self.base))
        source, dest = self.base / 'move-source', self.base / 'move-dest'
        source.mkdir(); dest.mkdir()
        (source / 'payload').write_text('retained source')
        (dest / 'payload').write_text('retained destination')
        with self.assertRaisesRegex(RuntimeError, 'destination exists'):
            switch.move(source, dest, None, 'probe')
        self.assertEqual((dest / 'payload').read_text(), 'retained destination')
        real = Path.stat
        def other_volume(path, *args, **kwargs):
            s = real(path, *args, **kwargs)
            if path == source:
                values = list(s); values[2] = s.st_dev + 1
                return os.stat_result(values)
            return s
        with mock.patch.object(Path, 'stat', other_volume):
            with self.assertRaisesRegex(RuntimeError, 'same-volume'):
                switch.move(source, self.base / 'new-destination', None, 'probe')
        self.assertEqual((source / 'payload').read_text(), 'retained source')


if __name__ == '__main__':
    unittest.main()
