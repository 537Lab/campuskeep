"""R1/R2 minimal synthetic regressions; run with unittest discover, no providers."""
import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import test_offline_replay as fixtures

REPO = Path(__file__).resolve().parents[1]


class ReplayVersions(unittest.TestCase):
    setUp = fixtures.OfflineReplay.setUp
    write_manifest = fixtures.OfflineReplay.write_manifest

    def updated_manifest(self):
        path = self.snapshot / 'manifest.json'
        value = json.loads(path.read_text())
        endpoints = []
        for family in ('assignments', 'announcements'):
            body = copy.deepcopy(self.synthetic[family])
            body[0]['due_at' if family == 'assignments' else 'message'] = (
                '2035-02-04T10:00:00Z' if family == 'assignments' else '<p>After</p>')
            relative = 'synthetic/update-' + family + '.json'
            (self.snapshot / relative).write_text(json.dumps(body))
            endpoints.append({'scope': 'course_99', 'family': family, 'path': relative,
                              'observed_at': '2035-01-02T00:00:00Z', 'complete': True})
        value['rounds'].append({'id': 'update', 'run_id': 'update-run',
                                'captured_at': '2035-01-02T00:00:00Z', 'endpoints': endpoints})
        path.write_text(json.dumps(value))
        return path

    def due(self):
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            return json.loads(db.execute("select body from objects where scope='course_99' and kind='assignments'").fetchone()[0])['due_at']

    def test_updated_manifest_repeated_three_times(self):
        from offline_replay import replay
        path = self.updated_manifest()
        results = [replay(self.root, path) for _ in range(3)]
        self.assertEqual([r['status'] for r in results], ['applied'] * 3)
        self.assertEqual([r['change_count'] for r in results], [6, 0, 0])

    def test_corrupt_latest_payload_cannot_roll_back_last_success(self):
        from offline_replay import replay
        path = self.updated_manifest()
        self.assertEqual(replay(self.root, path)['status'], 'applied')
        (self.snapshot / 'synthetic/update-assignments.json').write_text('{broken')
        result = replay(self.root, path)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(self.due(), '2035-02-04T10:00:00Z')
        self.assertEqual(result['change_count'], 0)
        checkpoint = json.loads((self.data / 'SYNC_CHECKPOINT.json').read_text())
        self.assertNotEqual(checkpoint['state'], 'complete')
        self.assertNotIn('course_99', checkpoint['scopes'])

    def test_old_manifest_cannot_override_new_success(self):
        from offline_replay import replay
        path = self.updated_manifest()
        replay(self.root, path)
        self.write_manifest()
        result = replay(self.root, path)
        self.assertEqual(self.due(), '2035-02-04T10:00:00Z')
        self.assertEqual(result['change_count'], 0)

    def test_equal_observation_conflict_is_rejected(self):
        from offline_replay import replay
        path = self.updated_manifest()
        replay(self.root, path)
        value = json.loads(path.read_text()); value['rounds'] = [value['rounds'][-1]]
        value['rounds'][0]['run_id'] = 'conflict-run'
        path.write_text(json.dumps(value))
        update = self.snapshot / 'synthetic/update-assignments.json'
        body = json.loads(update.read_text()); body[0]['due_at'] = '2035-02-09T10:00:00Z'
        update.write_text(json.dumps(body))
        result = replay(self.root, path)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(self.due(), '2035-02-04T10:00:00Z')

    def test_run_identity_rebinding_is_rejected(self):
        from offline_replay import replay
        path = self.updated_manifest(); replay(self.root, path)
        value = json.loads(path.read_text()); value['rounds'] = [value['rounds'][-1]]
        value['rounds'][0]['endpoints'][0]['observed_at'] = '2035-01-03T00:00:00Z'
        path.write_text(json.dumps(value))
        self.assertEqual(replay(self.root, path)['status'], 'partial')
        self.assertEqual(self.due(), '2035-02-04T10:00:00Z')

    def test_late_failure_rolls_back_all_versions_of_family_in_call(self):
        from offline_replay import replay, _record_version
        from unittest.mock import patch
        path = self.updated_manifest()
        # Seed only the initial successful versions.
        value = json.loads(path.read_text()); initial = copy.deepcopy(value)
        initial['rounds'] = initial['rounds'][:2]
        path.write_text(json.dumps(initial)); replay(self.root, path)
        # Two newer valid versions in one call; the second fails in Store.
        later = copy.deepcopy(value['rounds'][-1]); later['id'] = 'later'
        later['run_id'] = 'later-run'
        for endpoint in later['endpoints']:
            endpoint['observed_at'] = '2035-01-03T00:00:00Z'
        value['rounds'].append(later); path.write_text(json.dumps(value))
        def fail(db, key, head, identity):
            _record_version(db, key, head, identity)
            if identity[0] == 'later-run' and key[1] == 'assignments':
                raise RuntimeError('synthetic_late_failure')
        with patch('offline_replay._record_version', side_effect=fail):
            result = replay(self.root, path)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(self.due(), '2035-02-02T10:00:00Z')
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            self.assertEqual(db.execute("select count(*) from offline_replay_successes where family='assignments' and run in ('update-run','later-run')").fetchone()[0], 0)
            self.assertEqual(json.loads(db.execute("select body from objects where scope='course_99' and kind='announcements'").fetchone()[0])['message'], '<p>After</p>')

    def test_store_write_outside_replay_cannot_be_overwritten(self):
        from offline_replay import replay
        from sync import Store
        path = self.updated_manifest(); replay(self.root, path)
        store = Store(self.data)
        newer = copy.deepcopy(self.synthetic['assignments'])
        newer[0]['due_at'] = '2035-02-12T10:00:00Z'
        store.ingest('course_99', 'assignments', newer, 'external-success',
                     observed_at='2035-01-05T00:00:00Z')
        store.db.close()
        result = replay(self.root, path)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(self.due(), '2035-02-12T10:00:00Z')
        self.assertEqual(result['change_count'], 0)

    def test_out_of_order_rounds_use_observation_time(self):
        from offline_replay import replay
        path = self.updated_manifest()
        value = json.loads(path.read_text()); value['rounds'].reverse()
        path.write_text(json.dumps(value))
        first = replay(self.root, path)
        self.assertEqual(first['status'], 'applied')
        self.assertEqual(self.due(), '2035-02-04T10:00:00Z')
        self.assertEqual(replay(self.root, path)['change_count'], 0)

    def test_unversioned_existing_state_fails_closed(self):
        from offline_replay import replay
        from sync import Store
        store = Store(self.data)
        store.ingest('course_99', 'assignments', self.synthetic['assignments'], 'legacy',
                     observed_at='2035-01-04T00:00:00Z')
        store.db.close()
        result = replay(self.root, self.updated_manifest())
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(self.due(), '2035-02-02T10:00:00Z')
        self.assertTrue(any(f['reason'] == 'existing_family_version_unknown'
                            for r in result['rounds'] for f in r['endpoints_failed']))

    def test_version_marker_failure_rolls_back_store_transaction(self):
        from offline_replay import replay, _record_version
        from unittest.mock import patch
        path = self.updated_manifest(); replay(self.root, path)
        value = json.loads(path.read_text()); value['rounds'] = [value['rounds'][-1]]
        value['rounds'][0]['run_id'] = 'next-run'
        for endpoint in value['rounds'][0]['endpoints']:
            endpoint['observed_at'] = '2035-01-03T00:00:00Z'
        path.write_text(json.dumps(value))
        update = self.snapshot / 'synthetic/update-assignments.json'
        body = json.loads(update.read_text()); body[0]['due_at'] = '2035-02-10T10:00:00Z'
        update.write_text(json.dumps(body))
        def fail(db, key, head, identity):
            _record_version(db, key, head, identity)
            if key[1] == 'assignments':
                raise RuntimeError('synthetic_transaction_failure')
        with patch('offline_replay._record_version', side_effect=fail):
            result = replay(self.root, path)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(self.due(), '2035-02-04T10:00:00Z')
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            self.assertEqual(db.execute("select count(*) from offline_replay_successes where run='next-run' and family='assignments'").fetchone()[0], 0)
            self.assertEqual(db.execute("select count(*) from observations where run='next-run' and kind='assignments'").fetchone()[0], 0)
        self.assertEqual(replay(self.root, path)['change_count'], 1)

    def test_empty_success_does_not_restore_from_older_round(self):
        from offline_replay import replay
        path = self.updated_manifest()
        (self.snapshot / 'synthetic/update-assignments.json').write_text('[]')
        replay(self.root, path)
        self.assertEqual(replay(self.root, path)['change_count'], 0)
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            self.assertEqual(db.execute("select state from objects where scope='course_99' and kind='assignments'").fetchone()[0], 'missing')



class ReplayFilesystem(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='rc2-r2-', dir='/private/tmp')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'private'; self.root.mkdir(mode=0o700)
        self.outside = self.base / 'protected'; self.outside.mkdir(mode=0o700)
        (self.outside / 'sentinel').write_text('KEEP')

    def probe(self, operation, setup=''):
        code = f'''import sys,os,sqlite3
from pathlib import Path
sys.path.insert(0, {str(REPO / 'tools')!r})
from replay_offline_snapshot import _guard
root=Path({str(self.root)!r})
outside=Path({str(self.outside)!r})
{setup}
_guard(root)
try:
 {operation}
except PermissionError:
 print('DENIED')
else:
 print('BYPASS')
'''
        result = subprocess.run([sys.executable, '-I', '-B', '-c', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'DENIED')
        self.assertEqual((self.outside / 'sentinel').read_text(), 'KEEP')

    def test_manifest_symlink_rejected_before_read(self):
        sys.path.insert(0, str(REPO / 'src'))
        from offline_replay import _load_manifest, ReplayError
        source = self.outside / 'manifest.json'
        source.write_text(json.dumps({'schema':'campuskeep.offline-replay.v1','rounds':[
            {'id':'r','run_id':'r','captured_at':'2035-01-01T00:00:00Z','endpoints':[
                {'scope':'course_1','family':'assignments','path':'../private/payload.json'}]}]}))
        (self.root / 'payload.json').write_text('[]')
        link = self.root / 'manifest.json'; link.symlink_to(source)
        with self.assertRaises(ReplayError):
            _load_manifest(self.root, link)

    def test_dirfd_relative_open(self):
        # cwd is allowed, but the descriptor points to the protected sibling.
        self.probe("os.open('escaped',os.O_WRONLY|os.O_CREAT,0o600,dir_fd=fd)",
                   "fd=os.open(outside,os.O_RDONLY|os.O_DIRECTORY);os.chdir(root)")
        self.assertFalse((self.outside / 'escaped').exists())

    def test_rename_outside(self):
        (self.root / 'candidate').write_text('REPLACE')
        self.probe("os.replace(root/'candidate',outside/'sentinel')")

    def test_sqlite_encoded_uri(self):
        encoded = str(self.root) + '/%2e%2e/protected/escape.sqlite3'
        self.probe(f"sqlite3.connect({'file:' + encoded + '?mode=rwc'!r},uri=True)")
        self.assertFalse((self.outside / 'escape.sqlite3').exists())

    def test_symlink_payload_and_result_writes_denied(self):
        (self.root / 'alias').symlink_to(self.outside, target_is_directory=True)
        self.probe("open(root/'alias/sentinel').read()")
        self.probe("(root/'alias/sentinel').write_text('OVERWRITE')")

    def test_sqlite_readonly_encoded_escape_denied(self):
        path = str(self.root) + '/%2e%2e/protected/sentinel?mode=ro'
        self.probe(f"sqlite3.connect({'file:' + path!r},uri=True)")

    def test_private_database_alias_rejected_by_library(self):
        from offline_replay import replay, ReplayError
        fixture = fixtures.OfflineReplay(methodName='runTest')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        target = self.outside / 'sentinel'
        (fixture.data / 'history.sqlite3').symlink_to(target)
        with self.assertRaises(ReplayError):
            replay(fixture.root, fixture.snapshot / 'manifest.json')
        self.assertEqual(target.read_text(), 'KEEP')

    def test_dirfd_read_and_rename_denied(self):
        self.probe("os.open('sentinel',os.O_RDONLY,dir_fd=fd)",
                   "fd=os.open(outside,os.O_RDONLY|os.O_DIRECTORY);os.chdir(root)")
        (self.root / 'candidate').write_text('REPLACE')
        self.probe("os.rename('candidate','sentinel',src_dir_fd=inside,dst_dir_fd=fd)",
                   "inside=os.open(root,os.O_RDONLY|os.O_DIRECTORY);fd=os.open(outside,os.O_RDONLY|os.O_DIRECTORY)")

    def test_preopened_descriptor_cannot_be_wrapped(self):
        self.probe("open(fd,'r').read()", "fd=os.open(outside/'sentinel',os.O_RDONLY)")

    def test_hardlink_alias_denied(self):
        os.link(self.outside / 'sentinel', self.root / 'alias')
        self.probe("open(root/'alias','w')")

    def test_sqlite_attach_and_vacuum_escape_denied(self):
        # SQLite opens these targets natively, without Python open events.
        for sql in ("ATTACH DATABASE '%s' AS escaped", "VACUUM INTO '%s'"):
            statement = sql % (self.outside / 'escape.sqlite3')
            operation = ("db=sqlite3.connect(root/'safe.sqlite3')\n"
                         "try:\n db.execute(" + repr(statement) + ")\n"
                         "except sqlite3.DatabaseError:\n raise PermissionError('SQL_DENIED')")
            self.probe('exec(' + repr(operation) + ')')
        self.assertFalse((self.outside / 'escape.sqlite3').exists())

    def test_guarded_cli_allows_legitimate_replay(self):
        fixture = fixtures.OfflineReplay(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        result = subprocess.run([sys.executable, '-I', '-B', str(REPO / 'tools/replay_offline_snapshot.py'),
                                 '--root', str(fixture.root), '--manifest', str(fixture.snapshot / 'manifest.json')],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        status = json.loads(result.stdout)
        self.assertEqual(status['status'], 'applied')
        self.assertEqual(status['change_count'], 4)
        self.assertTrue((fixture.data / 'assistant_shared/STUDY_INDEX.json').is_file())



if __name__ == '__main__':
    unittest.main()
