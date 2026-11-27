"""离线学期档案预览、导出与零凭据泄露回归测试。"""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

_boot_tmp = tempfile.TemporaryDirectory(prefix='campuskeep-archive-boot-')
_boot_cfg = Path(_boot_tmp.name).resolve() / 'config.json'
_boot_cfg.write_text(json.dumps({'canvas_url': 'https://canvas.example.invalid', 'timezone': 'Asia/Shanghai', 'courses': []}), encoding="utf-8")
_prev_cfg = os.environ.get('CAMPUSKEEP_CONFIG')
os.environ['CAMPUSKEEP_CONFIG'] = str(_boot_cfg)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from local_files import version
from semester_archive import export_archive, preview_archive, reveal_archive
from study_portal import build as build_index
from sync import Store as SyncStore
from workbench_server import Workbench
from workbench_store import Store as PersonalStore
if _prev_cfg is None:
    os.environ.pop('CAMPUSKEEP_CONFIG', None)
else:
    os.environ['CAMPUSKEEP_CONFIG'] = _prev_cfg


class SemesterArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='campuskeep-archive-test-')
        self.private = Path(self.tmp.name).resolve()
        self.root = self.private / 'data'
        self.root.mkdir(mode=0o700)
        self.recordings = self.private / 'recordings'
        self.recordings.mkdir(mode=0o700)
        self.cfg_path = self.private / 'config.json'
        # 写入包含敏感字段的 config.json，验证导出包绝对不会泄露凭据
        self.cfg_path.write_text(json.dumps({
            'canvas_url': 'https://canvas.example.invalid',
            'canvas_token': 'SUPER_SECRET_TOKEN_SHOULD_NEVER_EXPORT',
            'timezone': 'Asia/Shanghai',
            'data_root': str(self.root),
            'recordings_root': str(self.recordings),
        }), encoding="utf-8")
        self.env = patch.dict(os.environ, {'CAMPUSKEEP_CONFIG': str(self.cfg_path)})
        self.env.start()
        self.addCleanup(self.env.stop)

        courses = [
            {'id': 1, 'course_code': 'CS101', 'name': 'CS101 · 程序设计',
             'workflow_state': 'available', 'term': {'id': 202601, 'name': '2026 秋'},
             'enrollments': [{'type': 'student', 'enrollment_state': 'active'}]},
            {'id': 2, 'course_code': 'MATH201', 'name': 'MATH201 · 线性代数',
             'workflow_state': 'available', 'term': {'id': 202601, 'name': '2026 秋'},
             'enrollments': [{'type': 'student', 'enrollment_state': 'active'}]},
        ]
        sync_store = SyncStore(self.root)
        sync_store.ingest('account', 'known_courses', courses, 'run-c')

        # 课程 1：带日期变化记录 + 两份同名不同 ID 讲义（一份已下载、一份未下载）
        a1_before = [{'id': 11, 'name': '实验一：链表', 'published': True,
                      'due_at': '2026-11-29T15:59:00Z',
                      'submission_types': ['online_upload'],
                      'description': '<p>实现双向链表并提交报告。</p>'}]
        a1_after = [{'id': 11, 'name': '实验一：链表', 'published': True,
                     'due_at': '2026-12-02T15:59:00Z',
                     'submission_types': ['online_upload'],
                     'description': '<p>实现双向链表并提交报告。</p>'}]
        sync_store.ingest('course_1', 'assignments', a1_before, 'run-a1', observed_at='2026-11-20T08:00:00Z')
        sync_store.ingest('course_1', 'assignments', a1_after, 'run-a2', observed_at='2026-11-22T08:00:00Z')

        f1_bytes = b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'
        f1 = {'id': 1001, 'course_id': 1, 'filename': '讲义.pdf', 'display_name': '讲义.pdf',
              'content-type': 'application/pdf', 'size': len(f1_bytes),
              'updated_at': '2026-11-20T00:00:00Z'}
        f2 = {'id': 1002, 'course_id': 1, 'filename': '讲义.pdf', 'display_name': '讲义.pdf',
              'content-type': 'application/pdf', 'size': 4096,
              'updated_at': '2026-11-21T00:00:00Z'}
        rev1 = version(f1)
        p1 = self.root / 'courses' / 'course_1' / 'files' / '1001' / rev1 / '讲义.pdf'
        p1.parent.mkdir(parents=True)
        p1.write_bytes(f1_bytes)
        sync_store.db.execute('insert into downloads values(?,?,?,?,?)',
                              ('course_1', '1001', rev1, str(p1), hashlib.sha256(f1_bytes).hexdigest()))
        sync_store.db.commit()
        sync_store.ingest('course_1', 'files', [f1, f2], 'run-f1')

        # 课程 2：一份同名讲义（已下载），验证不与课程 1 同名文件互相覆盖
        f3_bytes = b'Linear Algebra Notes\nMatrix rank and eigenvalues.\n'
        f3 = {'id': 2001, 'course_id': 2, 'filename': '讲义.md', 'display_name': '讲义.md',
              'content-type': 'text/markdown', 'size': len(f3_bytes),
              'updated_at': '2026-11-20T00:00:00Z'}
        rev3 = version(f3)
        p3 = self.root / 'courses' / 'course_2' / 'files' / '2001' / rev3 / '讲义.md'
        p3.parent.mkdir(parents=True)
        p3.write_bytes(f3_bytes)
        sync_store.db.execute('insert into downloads values(?,?,?,?,?)',
                              ('course_2', '2001', rev3, str(p3), hashlib.sha256(f3_bytes).hexdigest()))
        sync_store.db.commit()
        sync_store.ingest('course_2', 'files', [f3], 'run-f2')
        sync_store.ingest('course_2', 'assignments', [
            {'id': 21, 'name': '矩阵分解习题', 'published': True,
             'due_at': '2026-12-01T15:59:00Z', 'submission_types': ['online_upload'],
             'description': '<p>完成 QR 分解证明。</p>'}
        ], 'run-a2')
        sync_store.db.commit()
        sync_store.db.close()

        build_index(self.root)
        personal = PersonalStore(self.root)
        personal.save_state('course_1/assignments/11', {
            'status': 'doing',
            'personal_due': 1796000000,
            'note': '先写测试用例，再完善内存边界检查。',
            'reminder_offset': 'off',
        }, event='test_seed')
        self.wb = Workbench(self.root, self.recordings, Path('/nonexistent'))

    def tearDown(self):
        self.tmp.cleanup()

    def test_preview_and_export_complete_offline_bundle(self):
        preview = preview_archive(self.wb)
        self.assertTrue(preview['ok'])
        self.assertEqual(preview['summary']['courses_count'], 2)
        self.assertEqual(preview['summary']['assignments_count'], 2)
        self.assertEqual(preview['summary']['files_available_count'], 2)
        self.assertEqual(preview['summary']['gaps_count'], 1)

        exported = export_archive(self.wb, include_files=True, include_notes=True, create_zip=True)
        self.assertTrue(exported['ok'])
        arc = exported['archive']
        arc_dir = self.private / 'exports' / arc['directory_name']
        self.assertTrue((arc_dir / 'index.html').is_file())
        self.assertTrue((arc_dir / 'MANIFEST.json').is_file())
        self.assertTrue((arc_dir / 'COVERAGE.md').is_file())
        self.assertTrue((self.private / 'exports' / arc['zip_name']).is_file())

        manifest = json.loads((arc_dir / 'MANIFEST.json').read_text(encoding="utf-8"))
        self.assertEqual(manifest['schema'], 'campuskeep.semester-archive.v1')
        self.assertEqual(len(manifest['copied_files']), 2)
        self.assertEqual(manifest['summary']['gaps_count'], 1)
        # 验证每个文件 SHA-256 与磁盘字节 100% 一致
        for item in manifest['files']:
            fpath = arc_dir / item['path']
            self.assertTrue(fpath.is_file(), item['path'])
            actual_sha = hashlib.sha256(fpath.read_bytes()).hexdigest()
            self.assertEqual(actual_sha, item['sha256'])

        # 同名文件分别保留，内容未覆盖
        copied_paths = [c['relative_path'] for c in manifest['copied_files']]
        self.assertEqual(len(set(copied_paths)), 2)

        # 验证离线 HTML 自包含、无外部脚本，且绝对不泄露凭据
        html_text = (arc_dir / 'index.html').read_text(encoding="utf-8")
        self.assertIn('实验一：链表', html_text)
        self.assertIn('先写测试用例，再完善内存边界检查', html_text)
        self.assertNotIn('<script src="http', html_text)
        self.assertNotIn('SUPER_SECRET_TOKEN_SHOULD_NEVER_EXPORT', html_text)

        # 验证 ZIP 内容完整且不含敏感信息
        with zipfile.ZipFile(self.private / 'exports' / arc['zip_name']) as zf:
            names = zf.namelist()
            self.assertTrue(any(n.endswith('/index.html') for n in names))
            self.assertTrue(any(n.endswith('/MANIFEST.json') for n in names))
            for n in names:
                self.assertNotIn('config.json', n)
                if n.endswith(('.html', '.json', '.md')):
                    self.assertNotIn('SUPER_SECRET_TOKEN_SHOULD_NEVER_EXPORT', zf.read(n).decode('utf-8', errors='ignore'))

    def test_scope_filtering_and_invalid_reveal_rejected(self):
        exported = export_archive(self.wb, scopes=['course_1'], include_files=True, include_notes=True, create_zip=False)
        arc_dir = self.private / 'exports' / exported['archive']['directory_name']
        html_text = (arc_dir / 'index.html').read_text(encoding="utf-8")
        self.assertIn('实验一：链表', html_text)
        self.assertNotIn('矩阵分解习题', html_text)

        with self.assertRaises(ValueError):
            reveal_archive(self.wb, '../etc')
        with self.assertRaises(ValueError):
            reveal_archive(self.wb, 'nonexistent_id_123')


if __name__ == '__main__':
    unittest.main()
