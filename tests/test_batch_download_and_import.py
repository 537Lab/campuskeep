"""测试批量课件下载、打开本地课程目录与历史已下载课件安全导入。"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

from sync import Store
from local_files import Catalog, version
from import_local_downloads import import_downloads


class LocalDownloadsImportTest(unittest.TestCase):
    """验证只读源目录、SHA-256 校验与 st_nlink==1 普通拷贝导入逻辑。"""

    def test_import_matching_versions_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            src_root = base / 'src_data'
            dst_root = base / 'dst_data'
            src_root.mkdir()
            dst_root.mkdir()

            payload = b'%PDF-1.4\nhello campuskeep\n%%EOF\n'
            digest = hashlib.sha256(payload).hexdigest()
            file_meta = {
                'id': 9001,
                'course_id': 70588,
                'filename': 'Week1_Notes.pdf',
                'display_name': 'Week1_Notes.pdf',
                'content-type': 'application/pdf',
                'size': len(payload),
                'updated_at': '2026-10-01T10:00:00Z',
                'url': 'https://canvas.example.edu/courses/70588/files/9001/download',
            }
            rev = version(file_meta)

            # 构造源目录与已下载文件
            src_store = Store(src_root)
            src_store.ingest('course_70588', 'files', [file_meta], 'run-1', observed_at='2026-10-01T10:00:00Z')
            src_file = src_root / 'courses' / 'course_70588' / 'files' / '9001' / rev / 'Week1_Notes.pdf'
            src_file.parent.mkdir(parents=True)
            src_file.write_bytes(payload)
            src_store.db.execute(
                'INSERT INTO downloads VALUES(?,?,?,?,?)',
                ('course_70588', '9001', rev, str(src_file), digest),
            )
            src_store.db.commit()
            src_store.db.close()

            # 构造目标目录（仅有元数据，尚未下载）
            dst_store = Store(dst_root)
            dst_store.ingest('course_70588', 'files', [file_meta], 'run-2', observed_at='2026-10-02T10:00:00Z')
            dst_store.db.commit()
            dst_store.db.close()

            before = Catalog(dst_root, 'https://canvas.example.edu')
            self.assertEqual(before.entries[0]['status'], 'VERSION_NOT_DOWNLOADED')

            summary = import_downloads(src_root, dst_root, 'https://canvas.example.edu')
            self.assertEqual(summary['matched'], 1)
            self.assertEqual(summary['imported'], 1)
            self.assertEqual(summary['available_after'], 1)

            after = Catalog(dst_root, 'https://canvas.example.edu')
            self.assertEqual(after.entries[0]['status'], 'AVAILABLE')
            with after.open_verified(after.entries[0]['key']) as verified:
                self.assertEqual(os.stat(verified.path).st_nlink, 1)
                self.assertEqual(verified.path.read_bytes(), payload)

            # 幂等重跑
            again = import_downloads(src_root, dst_root, 'https://canvas.example.edu')
            self.assertEqual(again['imported'], 0)
            self.assertEqual(again['skipped_already'], 1)

    def test_file_open_policy_allows_python_and_blocks_executables(self):
        import rc_runtime
        self.assertIn('.py', rc_runtime.TEXT_EDITOR_SUFFIXES)
        self.assertNotIn('.py', rc_runtime.BLOCKED_OPEN_SUFFIXES)
        self.assertIn('.command', rc_runtime.BLOCKED_OPEN_SUFFIXES)
        self.assertIn('.exe', rc_runtime.BLOCKED_OPEN_SUFFIXES)


if __name__ == '__main__':
    unittest.main()
