import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))

from material_ledger import build_material_ledger, render_ledger_markdown
from sync import BIND_DOWNLOAD, Store, digest, packed


def material(fid, name, day=1, **fields):
    return dict(id=fid, filename=name, updated_at=f'2026-09-{day:02}T12:00:00Z', **fields)


class MaterialLedgerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)

    def observe(self, files, day=1, scope='course_1'):
        self.store.ingest(scope, 'files', files, f'run-{day}',
                          observed_at=f'2026-09-{day:02}T13:00:00Z')

    def download(self, body, data, scope='course_1'):
        # Match the sync writer independently of the ledger's version lookup.
        version = digest(packed({key: body.get(key) for key in
                                 ('id', 'updated_at', 'modified_at', 'size', 'filename')}).encode())
        fid = str(body['id'])
        path = self.root / 'courses' / scope / 'files' / fid / version / body['filename']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        with self.store.db:
            self.store.db.execute(BIND_DOWNLOAD, (scope, fid, version, str(path), digest(data)))
        return path

    def test_empty_directory_without_history(self):
        root = self.root / 'empty'
        root.mkdir()
        ledger = build_material_ledger(root)
        self.assertEqual(ledger['status'], 'empty')
        self.assertEqual(ledger['courses'], {})
        self.assertFalse(any(ledger['summary'].values()))
        self.assertEqual(list(root.iterdir()), [])

    def test_same_id_downloads_and_markdown(self):
        old = material(7, '第1讲|讲义.pdf')
        new = material(7, '第1讲|讲义.pdf', 2)
        self.observe([old])
        self.download(old, b'old')
        self.observe([new], 2)
        self.download(new, b'new')
        ledger = build_material_ledger(self.root)
        self.assertEqual(ledger['summary'], dict(silently_replaced=1, local_hash_drift=0,
                                                 missing_local_copy=0))
        change, = ledger['courses']['course_1']['silently_replaced']
        self.assertEqual(change['old']['hash8'], digest(b'old')[:8])
        self.assertEqual(change['new']['hash8'], digest(b'new')[:8])
        self.assertEqual(change['new']['run'], 'run-2')
        report = render_ledger_markdown(ledger)
        for text in ('变更速报', '疑似静默替换', '旧版', '新版', 'course_1',
                     r'第1讲\|讲义.pdf', digest(b'old')[:8], digest(b'new')[:8]):
            self.assertIn(text, report)
        json.dumps(ledger)

    def test_new_id_same_name_and_undownloaded_revision(self):
        old = material(1, '数据.csv')
        new = material(2, '数据.csv', 2)
        self.observe([old])
        self.download(old, b'csv')
        self.observe([new], 2)
        course = build_material_ledger(self.root)['courses']['course_1']
        change, = course['silently_replaced']
        self.assertEqual((change['old']['id'], change['new']['id']), ('1', '2'))
        self.assertIsNone(change['new']['hash8'])
        missing, = course['missing_local_copy']
        self.assertEqual(missing['id'], '2')
        self.assertEqual(missing['reason'], 'not_downloaded')

    def test_coexisting_names_are_not_a_replacement(self):
        self.observe([material(4, '实验.pdf'), material(5, '实验.pdf')])
        ledger = build_material_ledger(self.root)
        self.assertEqual(ledger['summary']['silently_replaced'], 0)
        self.assertEqual(ledger['summary']['missing_local_copy'], 2)

    def test_downloads_alone_with_root_alias(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        self.download(material(1, '讲义.pdf'), b'old')
        self.download(material(1, '讲义修订.pdf', 2), b'new')
        ledger = build_material_ledger(alias)
        change, = ledger['courses']['course_1']['silently_replaced']
        self.assertEqual(change['old']['name'], '讲义.pdf')
        self.assertEqual(change['new']['name'], '讲义修订.pdf')
        self.assertEqual(ledger['summary']['missing_local_copy'], 0)

    def test_only_old_download_does_not_cover_visible_version(self):
        old = material(3, '作业说明.pdf')
        new = material(3, '作业说明.pdf', 2)
        self.observe([old])
        self.download(old, b'old')
        self.observe([new], 2)
        course = build_material_ledger(self.root)['courses']['course_1']
        missing, = course['missing_local_copy']
        self.assertEqual(missing['last_seen'], '2026-09-02T13:00:00Z')
        self.assertEqual(missing['version'], course['silently_replaced'][0]['new']['version'])

    def test_personal_annotations_and_missing_path(self):
        pdf = material(1, '讲义.pdf')
        slides = material(2, '课件.pptx')
        self.observe([pdf, slides, material(3, '隐藏.pdf', hidden=True)])
        path = self.download(pdf, b'original')
        path.write_bytes(b'notes')
        self.download(slides, b'slides').unlink()
        ledger = build_material_ledger(self.root)
        course = ledger['courses']['course_1']
        drift, = course['local_hash_drift']
        self.assertEqual(drift['hash8'], digest(b'original')[:8])
        self.assertEqual(drift['actual_hash8'], digest(b'notes')[:8])
        missing, = course['missing_local_copy']
        self.assertEqual((missing['id'], missing['reason']), ('2', 'path_missing'))
        self.assertIn('保留个人批注', render_ledger_markdown(ledger))
        self.assertEqual(path.read_bytes(), b'notes')

    def test_course_filter_and_cli(self):
        body = material(5, '教材.pdf')
        self.observe([body])
        self.download(body, b'one')
        self.observe([body], scope='course_2')
        self.observe([body], scope='group_3')
        ledger = build_material_ledger(self.root)
        self.assertEqual(set(ledger['courses']), {'course_1', 'course_2'})
        self.assertEqual(ledger['summary']['silently_replaced'], 0)
        filtered = build_material_ledger(self.root, course_scope='course_1')
        self.assertEqual(list(filtered['courses']), ['course_1'])
        self.assertFalse(any(filtered['summary'].values()))
        command = [sys.executable, '-B', '-m', 'material_ledger', str(self.root),
                   '--course', 'course_1']
        output = subprocess.check_output(command + ['--json'], cwd=SRC, text=True)
        self.assertEqual(json.loads(output), filtered)
        self.assertEqual(subprocess.check_output(command, cwd=SRC, text=True).strip(),
                         render_ledger_markdown(filtered).strip())

    def test_closed_wal_database_remains_byte_identical_without_sidecars(self):
        self.observe([material(4, '实验.pdf')])
        self.assertEqual(self.store.db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0], 0)
        self.store.db.close()
        # macOS SQLite can retain empty WAL and SHM files after close.
        root = self.root / 'standalone'
        root.mkdir()
        db = root / 'history.sqlite3'
        shutil.copyfile(self.root / db.name, db)
        before = db.read_bytes(), db.stat().st_mtime_ns
        self.assertEqual(list(root.iterdir()), [db])
        self.assertEqual(build_material_ledger(root)['summary']['missing_local_copy'], 1)
        self.assertEqual((db.read_bytes(), db.stat().st_mtime_ns), before)
        self.assertEqual(list(root.iterdir()), [db])

    def test_active_wal_and_shm_are_unchanged(self):
        self.observe([material(5, '课件.pdf')])
        def evidence():
            return {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in self.root.glob('history.sqlite3*')}

        before = evidence()
        self.assertTrue(before['history.sqlite3-wal'][0])
        self.assertTrue(before['history.sqlite3-shm'][0])
        self.assertEqual(build_material_ledger(self.root)['summary']['missing_local_copy'], 1)
        self.assertEqual(evidence(), before)
