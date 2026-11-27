"""Synthetic privacy checks for the optional cloud export; no real account is used."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from settings import MIRROR_NAME
from sync import Failure, FolderAdapter, RcloneAdapter, assert_safe_remote_mirror


class CloudExportPrivacy(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root = base / 'private-data'
        self.root.mkdir()
        shared = self.root / 'assistant_shared'
        (shared / 'items').mkdir(parents=True)
        (self.root / 'summaries' / 'group_42').mkdir(parents=True)
        (self.root / 'summaries' / 'group_42' / 'Groups.txt').write_text(
            'Private member: Example Student', encoding='utf8')
        (self.root / 'LATEST_CHANGES.txt').write_text(
            'members updated: Example Student', encoding='utf8')
        (shared / 'STUDY_INDEX.json').write_text(
            '{"own_groups":[{"body":{"members":["Example Student"]}}]}', encoding='utf8')
        (shared / 'alias.md').symlink_to(shared / 'STUDY_INDEX.json')
        (shared / 'GPT_START_HERE.md').write_text('Read the current notices.', encoding='utf8')
        (shared / 'items' / 'assignment.md').write_text('Assignment details.', encoding='utf8')
        course = self.root / 'courses' / 'course_7' / 'files'
        course.mkdir(parents=True)
        (course / 'lecture.pdf').write_bytes(b'%PDF-1.4 synthetic course material')
        self.destination = base / 'cloud-folder'
        self.destination.mkdir()

    def test_fresh_export_keeps_local_raw_data_but_not_cloud_member_index(self):
        for all_files in (False, True):
            with self.subTest(mirror_all_files=all_files):
                destination = self.destination / str(all_files)
                destination.mkdir()
                adapter = FolderAdapter({'folder': str(destination),
                                         'mirror_all_files': all_files})
                adapter.publish(self.root)
                adapter.finalize(self.root)
                mirror = destination / MIRROR_NAME
                self.assertFalse((mirror / 'summaries').exists())
                self.assertFalse((mirror / 'LATEST_CHANGES.txt').exists())
                self.assertFalse((mirror / 'assistant_shared' / 'STUDY_INDEX.json').exists())
                self.assertFalse((mirror / 'assistant_shared' / 'STUDY_INDEX.json.txt').exists())
                self.assertFalse((mirror / 'assistant_shared' / 'alias.md.txt').exists())
                self.assertTrue((mirror / 'assistant_shared' / 'GPT_START_HERE.md.txt').is_file())
                self.assertTrue((mirror / 'assistant_shared' / 'items' / 'assignment.md.txt').is_file())
                self.assertTrue((mirror / 'courses' / 'course_7' / 'files' / 'lecture.pdf').is_file())
                self.assertNotIn('Example Student', ''.join(
                    p.read_text(encoding='utf8', errors='ignore') for p in mirror.rglob('*') if p.is_file()))
        self.assertTrue((self.root / 'summaries' / 'group_42' / 'Groups.txt').exists())
        self.assertTrue((self.root / 'LATEST_CHANGES.txt').exists())
        self.assertIn('Example Student', (self.root / 'assistant_shared' / 'STUDY_INDEX.json').read_text())

    def test_existing_sensitive_export_fails_closed_without_deleting(self):
        mirror = self.destination / MIRROR_NAME
        sensitive = mirror / 'assistant_shared' / 'STUDY_INDEX.json.txt'
        sensitive.parent.mkdir(parents=True)
        sensitive.write_text('previously exported member data', encoding='utf8')
        with self.assertRaisesRegex(Failure, 'unsafe_existing_cloud_mirror'):
            FolderAdapter({'folder': str(self.destination)}).publish(self.root)
        self.assertEqual(sensitive.read_text(), 'previously exported member data')
        self.assertFalse((mirror / 'assistant_shared' / 'GPT_START_HERE.md.txt').exists())

    def test_remote_probe_rejects_old_index_before_copy(self):
        calls = []
        def fake_run(args, timeout=0, profile=None):
            calls.append(args)
            listing = b'assistant_shared/\ncourses/\n' if len(calls) == 1 else b'STUDY_INDEX.json.txt\n'
            return subprocess.CompletedProcess(args, 0, listing, b'')
        with patch('bridge_runtime.run', fake_run):
            with self.assertRaisesRegex(Failure, 'unsafe_existing_cloud_mirror'):
                RcloneAdapter({'remote': 'study:dedicated'}).publish(self.root)
        self.assertEqual([call[0] for call in calls], ['lsf', 'lsf'])
        self.assertTrue(all('--max-depth' in call for call in calls))

    def test_remote_probe_rejects_old_summaries_without_scanning_every_file(self):
        calls = []
        def fake_run(args, timeout=0):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, b'summaries/\ncourses/\n', b'')
        with self.assertRaisesRegex(Failure, 'unsafe_existing_cloud_mirror'):
            assert_safe_remote_mirror(fake_run, 'study:dedicated')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:2], ['lsf', 'study:dedicated'])


if __name__ == '__main__':
    unittest.main()
