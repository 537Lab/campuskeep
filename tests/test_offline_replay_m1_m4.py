"""RC2 final blockers: disposable synthetic roots, real guarded CLI, no providers."""
import copy
import hashlib
import itertools
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_offline_replay as fixtures
import test_offline_replay_blockers as blockers
from offline_replay import replay, _payload_hash
from sync_checkpoint import Checkpoint

REPO = Path(__file__).resolve().parents[1]


class FinalBlockers(unittest.TestCase):
    setUp = fixtures.OfflineReplay.setUp
    write_manifest = fixtures.OfflineReplay.write_manifest
    updated_manifest = blockers.ReplayVersions.updated_manifest
    due = blockers.ReplayVersions.due

    def save(self, value):
        path = self.snapshot / 'manifest.json'
        path.write_text(json.dumps(value))
        return path

    def checkpoint(self):
        return json.loads((self.data / 'SYNC_CHECKPOINT.json').read_text())

    def test_m1_invalid_observation_preserves_success_and_checkpoint(self):
        path = self.updated_manifest()
        self.assertEqual(replay(self.root, path)['status'], 'applied')
        with sqlite3.connect(self.data / 'history.sqlite3') as db:
            success = db.execute("select last_success from endpoints where scope='course_99' and name='assignments'").fetchone()[0]
            heads = db.execute("select * from offline_replay_heads where scope='course_99' and family='assignments'").fetchall()
            objects = db.execute("select * from objects where scope='course_99' and kind='assignments'").fetchall()
        base = json.loads(path.read_text())
        # The old payload plus a new capture time must never become a new version.
        for value in ('MISSING', None, '', 'garbage', '2035-01-09T00:00:00'):
            with self.subTest(observed_at=value):
                manifest = copy.deepcopy(base)
                manifest['rounds'] = [manifest['rounds'][0]]
                row = manifest['rounds'][0]
                row.update(run_id='invalid-' + str(value), captured_at='2035-01-09T00:00:00Z')
                endpoint = next(e for e in row['endpoints'] if e['scope'] == 'course_99' and e['family'] == 'assignments')
                if value == 'MISSING':
                    endpoint.pop('observed_at')
                else:
                    endpoint['observed_at'] = value
                result = replay(self.root, self.save(manifest))
                self.assertEqual(result['status'], 'partial')
                self.assertEqual(self.due(), '2035-02-04T10:00:00Z')
                self.assertEqual(result['change_count'], 0)
                self.assertTrue(any(e['reason'] == 'manifest_observed_at' for r in result['rounds'] for e in r['endpoints_failed']))
                self.assertNotIn('course_99', self.checkpoint()['scopes'])
                with sqlite3.connect(self.data / 'history.sqlite3') as db:
                    self.assertEqual(db.execute("select last_success from endpoints where scope='course_99' and name='assignments'").fetchone()[0], success)
                    self.assertEqual(db.execute("select * from offline_replay_heads where scope='course_99' and family='assignments'").fetchall(), heads)
                    self.assertEqual(db.execute("select * from objects where scope='course_99' and kind='assignments'").fetchall(), objects)

    def test_m1_legal_old_and_new_snapshots(self):
        path = self.updated_manifest()
        newer = json.loads(path.read_text())
        self.write_manifest()
        self.assertEqual(replay(self.root, path)['status'], 'applied')
        self.assertEqual(self.due(), '2035-02-02T10:00:00Z')
        self.assertEqual(replay(self.root, self.save(newer))['status'], 'applied')
        self.assertEqual(self.due(), '2035-02-04T10:00:00Z')
        self.write_manifest()
        self.assertEqual(replay(self.root, path)['change_count'], 0)
        self.assertEqual(self.due(), '2035-02-04T10:00:00Z')

    def test_m2_conflicting_lower_group_all_permutations(self):
        # Check every group, including one below both a stored and an input head.
        for seeded in (False, True):
            for order in itertools.permutations(range(3)):
                with self.subTest(seeded=seeded, order=order):
                    f = FinalBlockers(methodName='runTest'); f.setUp()
                    try:
                        path = f.updated_manifest()
                        value = json.loads(path.read_text())
                        if seeded:
                            self.assertEqual(replay(f.root, path)['status'], 'applied')
                        rows = []
                        for i, observed in enumerate(('2035-01-01T00:00:00Z', '2035-01-01T08:00:00+08:00', '2035-01-03T00:00:00Z')):
                            row = copy.deepcopy(value['rounds'][-1])
                            row.update(id='v' + str(i), run_id='permutation-' + str(i))
                            row['endpoints'] = [row['endpoints'][0]]
                            endpoint = row['endpoints'][0]
                            endpoint.update(observed_at=observed, path='synthetic/permutation-' + str(i) + '.json')
                            body = copy.deepcopy(f.synthetic['assignments'])
                            body[0]['due_at'] = '2035-02-0' + str(5+i) + 'T10:00:00Z'
                            (f.snapshot / endpoint['path']).write_text(json.dumps(body))
                            rows.append(row)
                        value['rounds'] = [rows[i] for i in order]
                        result = replay(f.root, f.save(value))
                        self.assertEqual(result['status'], 'partial')
                        self.assertEqual(result['change_count'], 0)
                        self.assertEqual({e['reason'] for r in result['rounds'] for e in r['endpoints_failed']}, {'ambiguous_observation_order'})
                        with sqlite3.connect(f.data / 'history.sqlite3') as db:
                            self.assertEqual(db.execute("select count(*) from offline_replay_successes where run like 'permutation-%'").fetchone()[0], 0)
                            self.assertEqual(db.execute("select count(*) from objects where kind='assignments'").fetchone()[0], 2 if seeded else 0)
                        if seeded:
                            self.assertEqual(f.due(), '2035-02-04T10:00:00Z')
                    finally:
                        f.doCleanups()

    def test_m2_nonconflicting_permutations_replay_normally(self):
        for order in itertools.permutations(range(3)):
            with self.subTest(order=order):
                f = FinalBlockers(methodName='runTest'); f.setUp()
                try:
                    path = f.updated_manifest(); value = json.loads(path.read_text())
                    # Two identical lower versions expressed in different timezones.
                    rows = [copy.deepcopy(value['rounds'][0]), copy.deepcopy(value['rounds'][0]), value['rounds'][-1]]
                    rows[1].update(id='equivalent', run_id='equivalent-run')
                    for e in rows[1]['endpoints']:e['observed_at'] = '2035-01-01T08:00:00+08:00'
                    value['rounds'] = [rows[i] for i in order]
                    path = f.save(value)
                    self.assertEqual(replay(f.root, path)['status'], 'applied')
                    self.assertEqual(f.due(), '2035-02-04T10:00:00Z')
                    self.assertEqual(replay(f.root, path)['change_count'], 0)
                finally:f.doCleanups()

    def test_m3_failed_scope_stays_invalid_after_other_family_succeeds(self):
        path = self.write_manifest(); value = json.loads(path.read_text())
        later = value['rounds'][1]
        later['endpoints'] = [e for e in later['endpoints'] if e['scope'] == 'course_99' and e['family'] == 'announcements']
        path = self.save(value)
        result = replay(self.root, path, inject_failures=('course_99/assignments',))
        self.assertEqual(result['status'], 'partial')
        checkpoint = self.checkpoint()
        self.assertNotEqual(checkpoint['state'], 'complete')
        self.assertNotIn('course_99', checkpoint['scopes'])
        metadata = {'source': 'OFFLINE_REPLAY', 'round': later['id'],
                    'payload_hashes': [['announcements', _payload_hash(self.synthetic['announcements'])]]}
        cp = Checkpoint(self.data, 'reuse-probe')
        self.assertIsNone(cp.reuse('course_99', metadata))
        other = value['rounds'][0]
        metadata = {'source': 'OFFLINE_REPLAY', 'round': other['id'],
                    'payload_hashes': sorted([[e['family'], _payload_hash(json.loads((self.snapshot/e['path']).read_text()))] for e in other['endpoints'] if e['scope'] == 'course_42'])}
        self.assertIsNotNone(cp.reuse('course_42', metadata))

    def seed_pdf_cache(self):
        from sync import Store
        from local_files import version
        from study_portal import INDEX_SCHEMA
        # Valid synthetic one-page PDF; the existing cache must avoid extraction.
        chunks = [b'%PDF-1.4\n']; offsets = [0]
        bodies = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                  b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
                  b'<< /Length 46 >>\nstream\nBT /F1 12 Tf 20 100 Td (Synthetic RC2 PDF) Tj ET\nendstream',
                  b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
        for i, body in enumerate(bodies, 1):
            offsets.append(sum(map(len, chunks))); chunks.append(str(i).encode()+b' 0 obj\n'+body+b'\nendobj\n')
        xref = sum(map(len, chunks))
        chunks.append(b'xref\n0 6\n0000000000 65535 f \n'+b''.join(('%010d 00000 n \n'%n).encode() for n in offsets[1:]))
        chunks.append(('trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n'%xref).encode())
        pdf = b''.join(chunks)
        body = {'id': 907, 'course_id': 99, 'filename': 'synthetic.pdf', 'display_name': 'Synthetic RC2 PDF',
                'size': len(pdf), 'updated_at': '2035-01-01T00:00:00Z'}
        revision = version(body)
        path = self.data / 'courses/course_99/files/907' / revision / 'synthetic.pdf'
        path.parent.mkdir(parents=True); path.write_bytes(pdf)
        sha = hashlib.sha256(pdf).hexdigest()
        store = Store(self.data)
        store.ingest('course_99', 'referenced_file_907', body, 'pdf-cache-seed', complete=False, observed_at='2035-01-01T00:00:00Z')
        store.db.execute('insert into downloads values(?,?,?,?,?)', ('course_99','907',revision,str(path),sha))
        store.db.commit(); store.db.close()
        cache = self.data / 'assistant_shared/slides' / ('course_99_907_' + revision[:12] + '.json')
        cache.parent.mkdir(parents=True)
        cache.write_text(json.dumps({'index_schema': INDEX_SCHEMA, 'source_version': revision, 'source_sha256': sha,
                                     'slides': [{'ordinal': 1, 'title': 'Synthetic RC2 PDF', 'text': 'Synthetic RC2 PDF'}]}))
        return path, cache

    def cli(self):
        return subprocess.run([sys.executable, '-I', '-B', str(REPO/'tools/replay_offline_snapshot.py'),
                               '--root', str(self.root), '--manifest', str(self.snapshot/'manifest.json')], capture_output=True, text=True)

    def test_m4_real_cli_keeps_cached_pdf_index_and_catalog(self):
        path, cache = self.seed_pdf_cache()
        before = cache.read_bytes()
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        status = json.loads(result.stdout)
        index = json.loads((self.data/'assistant_shared/STUDY_INDEX.json').read_text())
        self.assertEqual(index['decks'][0]['index_status'], 'text_index_ready_visual_unverified')
        self.assertEqual(cache.read_bytes(), before)
        self.assertEqual(status['ingestion_status'], 'applied')
        self.assertEqual(status['projection_status'], 'applied')
        self.assertEqual(status['projection_failures'], [])
        probe = """import sys,json
from pathlib import Path
sys.path[:0]=[sys.argv[1],sys.argv[2]]
from replay_offline_snapshot import _guard
root=Path(sys.argv[3]);_guard(root)
import tempfile
tempfile.tempdir=str(root/'tmp')
from local_files import Catalog
catalog=Catalog(root/'data','https://canvas.example')
assert catalog.status=='READY',catalog.status
with catalog.open_verified(catalog.entries[0]['key']) as opened:
 assert opened.stream.read(5)==b'%PDF-'
print('CATALOG_FD_READ_PASS')
"""
        result = subprocess.run([sys.executable, '-I', '-B', '-c', probe, str(REPO/'tools'), str(REPO/'src'), str(self.root)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'CATALOG_FD_READ_PASS')
        self.assertEqual(self.cli().returncode, 0)

    def test_m4_real_cli_reports_projection_failure_separately(self):
        path, cache = self.seed_pdf_cache()
        path.write_bytes(b'corrupt PDF')  # Existing binding must reject this.
        result = self.cli()
        self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
        status = json.loads(result.stdout)
        self.assertEqual(status['status'], 'partial')
        self.assertEqual(status['ingestion_status'], 'applied')
        self.assertEqual(status['projection_status'], 'partial')
        self.assertEqual(status['projection_failures'][0]['key'], 'course_99/907')
        self.assertEqual(status['projection_failures'][0]['status'], 'index_failed')
        self.assertEqual(status['change_count'], 4)

    def test_m4_projection_exception_preserves_ingestion_receipt(self):
        with patch('study_portal.build', side_effect=RuntimeError('synthetic projection failure')):
            result = replay(self.root, self.snapshot/'manifest.json')
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['ingestion_status'], 'applied')
        self.assertEqual(result['projection_status'], 'failed')
        self.assertEqual(result['projection_error'], 'RuntimeError')
        self.assertEqual(result['change_count'], 4)
        self.assertEqual(self.due(), '2035-02-02T10:00:00Z')

    def test_m4_fd_target_and_relative_path_rejections(self):
        f = blockers.ReplayFilesystem(methodName='runTest'); f.setUp()
        try:
            f.probe("os.open('sentinel',os.O_RDONLY|os.O_NOFOLLOW,dir_fd=fd)",
                    "fd=os.open(outside,os.O_RDONLY|os.O_DIRECTORY);os.chdir(root)")
            f.probe("os.listdir(fd)", "fd=os.open(root.parent,os.O_RDONLY|os.O_DIRECTORY)")
            f.probe("os.open('sentinel',os.O_RDONLY|os.O_NOFOLLOW)", "os.chdir(root)")
            f.probe("os.unlink('sentinel',dir_fd=fd)", "fd=os.open(outside,os.O_RDONLY|os.O_DIRECTORY)")
        finally:
            f.doCleanups()


if __name__ == '__main__':
    unittest.main()
