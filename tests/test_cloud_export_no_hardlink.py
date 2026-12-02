"""Cloud exports must never share an inode with synced course files."""
import hashlib
import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

import sync

from local_files import Catalog, version
from sync import _link_or_copy_file, heal_cloud_export_hardlinks


class CloudExportNoHardlink(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_link_or_copy_writes_independent_inode(self):
        src = self.root / 'course.pdf'
        dst = self.root / 'cloud_export_v2' / 'course.pdf'
        src.write_bytes(b'%PDF cloud export fixture')

        _link_or_copy_file(src, dst)

        src_stat, dst_stat = src.lstat(), dst.lstat()
        self.assertEqual(src_stat.st_nlink, 1)
        self.assertEqual(dst_stat.st_nlink, 1)
        self.assertFalse(src_stat.st_dev == dst_stat.st_dev and src_stat.st_ino == dst_stat.st_ino)
        self.assertEqual(src.read_bytes(), dst.read_bytes())

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS native fclonefileat race')
    def test_fclonefileat_uses_open_fd_after_source_symlink_swap(self):
        source = self.root / 'source.pdf'
        parked = self.root / 'source.parked.pdf'
        outside = self.root / 'outside.pdf'
        destination = self.root / 'cloud_export_v2' / 'copy.pdf'
        original = b'original opened source content'
        source.write_bytes(original)
        outside.write_bytes(b'external file must never be exported')
        source_info = source.stat()
        real_open = os.open
        native_clone = sync.ctypes.CDLL(None, use_errno=True).fclonefileat
        native_clone.argtypes = [sync.ctypes.c_int, sync.ctypes.c_int,
                                 sync.ctypes.c_char_p, sync.ctypes.c_uint32]
        native_clone.restype = sync.ctypes.c_int
        opened_fds, clone_results = [], []

        def opened(path, flags, *args, **kwargs):
            fd = real_open(path, flags, *args, **kwargs)
            if path == source.name and kwargs.get('dir_fd') is not None:
                self.assertEqual(flags & os.O_NOFOLLOW, os.O_NOFOLLOW)
                opened_fds.append(fd)
                source.rename(parked)
                source.symlink_to(outside)
            return fd

        def clone(src_fd, parent, name, flags):
            self.assertEqual(opened_fds, [src_fd])
            self.assertTrue(source.is_symlink())
            info = os.fstat(src_fd)
            self.assertEqual((info.st_dev, info.st_ino),
                             (source_info.st_dev, source_info.st_ino))
            result = native_clone(src_fd, parent, name, flags)
            clone_results.append(result)
            return result

        library = mock.Mock()
        library.fclonefileat = mock.Mock(side_effect=clone)
        with mock.patch.object(sync.os, 'open', side_effect=opened), \
                mock.patch.object(sync.ctypes, 'CDLL', return_value=library):
            _link_or_copy_file(source, destination)

        self.assertEqual(clone_results, [0])  # Native success, not streaming fallback.
        library.fclonefileat.assert_called_once()
        info = destination.lstat()
        self.assertTrue(stat.S_ISREG(info.st_mode))
        self.assertFalse(destination.is_symlink())
        self.assertEqual(info.st_nlink, 1)
        self.assertNotEqual((info.st_dev, info.st_ino),
                            (source_info.st_dev, source_info.st_ino))
        self.assertEqual(destination.read_bytes(), original)
        self.assertNotEqual(destination.read_bytes(), outside.read_bytes())

    def test_heals_historical_course_hardlink_without_touching_source(self):
        self._assert_historical_hardlink_healed('slide.pdf')

    def test_heals_interrupted_legacy_uploading_and_restores_catalog(self):
        self._assert_historical_hardlink_healed('slide.pdf.uploading')

    def _assert_historical_hardlink_healed(self, filename):
        db_path = self.root / 'history.sqlite3'
        db = sqlite3.connect(db_path)
        try:
            with db:
                db.executescript('''
                    CREATE TABLE objects(scope TEXT,kind TEXT,id TEXT,body TEXT,hash TEXT,last_seen TEXT,state TEXT,first_missing TEXT,reason TEXT);
                    CREATE TABLE downloads(scope TEXT,id TEXT,version TEXT,path TEXT,hash TEXT);
                    CREATE TABLE endpoints(scope TEXT,name TEXT,status TEXT,checked TEXT,last_success TEXT);
                    CREATE TABLE changes(run TEXT,scope TEXT,kind TEXT,id TEXT,event TEXT,before TEXT,after TEXT);
                ''')
                body = {'id': 1, 'filename': 'slide.pdf', 'display_name': 'slide.pdf',
                        'size': len(b'%PDF original course slide'), 'updated_at': '2030-01-01T00:00:00Z'}
                revision = version(body)
                course_file = self.root / 'courses/course_42/files/1' / revision / 'slide.pdf'
                course_file.parent.mkdir(parents=True)
                original = b'%PDF original course slide'
                course_file.write_bytes(original)
                raw_body = json.dumps(body, ensure_ascii=False, sort_keys=True)
                db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?)',
                           ('course_42', 'files', '1', raw_body,
                            hashlib.sha256(raw_body.encode()).hexdigest(),
                            '2030-01-01T00:00:00Z', 'visible', None, 'fixture'))
                db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',
                           ('course_42', '1', revision, str(course_file), hashlib.sha256(original).hexdigest()))
        finally:
            db.close()

        export_file = self.root / 'cloud_export_v2/CampusKeep/我的课程/CS' / filename
        export_file.parent.mkdir(parents=True)
        os.link(course_file, export_file)
        source_before = course_file.lstat()
        source_digest = hashlib.sha256(course_file.read_bytes()).hexdigest()
        self.assertEqual(Catalog(self.root, 'https://canvas.invalid').entries[0]['status'], 'UNSAFE_PATH')

        self.assertEqual(heal_cloud_export_hardlinks(self.root), 1)

        source_after = course_file.lstat()
        self.assertEqual(source_after.st_nlink, 1)
        self.assertTrue(stat.S_ISREG(export_file.lstat().st_mode))
        self.assertEqual(export_file.lstat().st_nlink, 1)
        self.assertFalse(os.path.samefile(course_file, export_file))
        self.assertEqual(export_file.read_bytes(), original)
        self.assertEqual((source_after.st_dev, source_after.st_ino), (source_before.st_dev, source_before.st_ino))
        self.assertEqual(hashlib.sha256(course_file.read_bytes()).hexdigest(), source_digest)
        self.assertEqual(Catalog(self.root, 'https://canvas.invalid').entries[0]['status'], 'AVAILABLE')

    def test_existing_same_inode_destination_is_unlinked(self):
        src = self.root / 'source.pdf'
        dst = self.root / 'cloud_export_v2' / 'copy.pdf'
        dst.parent.mkdir(parents=True)
        src.write_bytes(b'independent copy required')
        os.link(src, dst)

        _link_or_copy_file(src, dst)

        self.assertEqual(src.lstat().st_nlink, 1)
        self.assertEqual(dst.lstat().st_nlink, 1)
        self.assertFalse(os.path.samefile(src, dst))
        self.assertEqual(src.read_bytes(), dst.read_bytes())

    def test_heal_does_not_follow_file_or_directory_symlinks(self):
        outside = self.root.parent / (self.root.name + '-outside.pdf')
        outside.write_bytes(b'external protected file')
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        linked = self.root / 'outside-hardlink.pdf'
        os.link(outside, linked)
        export = self.root / 'cloud_export_v2'
        export.mkdir()
        (export / 'linked-file.pdf').symlink_to(outside)
        (export / 'linked-dir').symlink_to(linked.parent, target_is_directory=True)
        outside_before = outside.lstat()
        link_before = linked.lstat()

        self.assertEqual(heal_cloud_export_hardlinks(self.root), 0)

        self.assertEqual((outside.lstat().st_dev, outside.lstat().st_ino, outside.lstat().st_nlink),
                         (outside_before.st_dev, outside_before.st_ino, outside_before.st_nlink))
        self.assertEqual((linked.lstat().st_dev, linked.lstat().st_ino, linked.lstat().st_nlink),
                         (link_before.st_dev, link_before.st_ino, link_before.st_nlink))
        self.assertTrue((export / 'linked-file.pdf').is_symlink())
        self.assertTrue((export / 'linked-dir').is_symlink())


    @unittest.skipIf(os.name == 'nt', 'POSIX directory descriptor race')
    def test_directory_swapped_after_check_never_traverses_courses(self):
        courses = self.root / 'data/courses'
        courses.mkdir(parents=True)
        original = courses / 'slide.pdf'
        original.write_bytes(b'protected course content')
        os.link(original, courses / 'second.pdf')
        before = original.stat()
        real_lstat = os.lstat
        for timing in ('before_open', 'after_open'):
            with self.subTest(timing=timing):
                export = self.root / 'cloud_export_v2'
                export.mkdir(exist_ok=True)
                child = export / timing
                child.mkdir()
                parked = export / (timing + '.parked')
                swapped = []
                real_open = os.open

                def swap():
                    child.rename(parked)
                    child.symlink_to(courses, target_is_directory=True)
                    swapped.append(True)

                def checked(path, *args, **kwargs):
                    result = real_lstat(path, *args, **kwargs)
                    if timing == 'before_open' and path == timing and kwargs.get('dir_fd') is not None:
                        swap()
                    return result

                def opened(path, flags, *args, **kwargs):
                    fd = real_open(path, flags, *args, **kwargs)
                    if timing == 'after_open' and path == timing and kwargs.get('dir_fd') is not None:
                        swap()
                    return fd

                with mock.patch.object(sync.os, 'lstat', side_effect=checked), \
                        mock.patch.object(sync.os, 'open', side_effect=opened):
                    self.assertEqual(heal_cloud_export_hardlinks(self.root), 0)
                self.assertEqual(swapped, [True])
                self.assertTrue(child.is_symlink())
                self.assertEqual(original.read_bytes(), b'protected course content')
                after = original.stat()
                self.assertEqual((after.st_dev, after.st_ino, after.st_nlink),
                                 (before.st_dev, before.st_ino, before.st_nlink))
                self.assertTrue(os.path.samefile(original, courses / 'second.pdf'))

    @unittest.skipIf(os.name == 'nt', 'POSIX exclusive nofollow creation')
    def test_temporary_symlink_collision_cannot_redirect_writes(self):
        for publish in (False, True):
            with self.subTest(publish=publish):
                base = self.root / str(publish)
                export = base / 'cloud_export_v2'
                export.mkdir(parents=True)
                source = base / 'source.pdf'
                source.write_bytes(b'course bytes')
                destination = export / 'slide.pdf'
                os.link(source, destination)
                outside = base / 'outside.pdf'
                outside.write_bytes(b'never overwrite me')
                before = outside.stat()
                collision = 'occupied.uploading'
                (export / collision).symlink_to(outside)
                real_tmp, real_open = sync._unique_cloud_tmp, os.open
                candidates, exclusive_flags = [], []

                def candidate(parent, prefix):
                    candidates.append(True)
                    if len(candidates) == 1:
                        os.symlink(outside, collision, dir_fd=parent)
                        return collision
                    if len(candidates) == 2:
                        os.unlink(collision, dir_fd=parent)
                    return real_tmp(parent, prefix)

                def opened(path, flags, *args, **kwargs):
                    if flags & os.O_CREAT:
                        exclusive_flags.append(flags)
                        self.assertIsInstance(kwargs.get('dir_fd'), int)
                    return real_open(path, flags, *args, **kwargs)

                # Force the streaming fallback even on APFS, so O_EXCL is exercised.
                with mock.patch.object(sync, '_unique_cloud_tmp', side_effect=candidate), \
                        mock.patch.object(sync.ctypes, 'CDLL', side_effect=AttributeError), \
                        mock.patch.object(sync.os, 'open', side_effect=opened):
                    if publish:
                        _link_or_copy_file(source, destination)
                    else:
                        self.assertEqual(heal_cloud_export_hardlinks(base), 1)
                self.assertGreaterEqual(len(candidates), 2)
                self.assertGreaterEqual(len(exclusive_flags), 2)
                for flags in exclusive_flags:
                    self.assertEqual(flags & (os.O_EXCL | os.O_NOFOLLOW),
                                     os.O_EXCL | os.O_NOFOLLOW)
                self.assertTrue((export / collision).is_symlink())
                self.assertEqual(outside.read_bytes(), b'never overwrite me')
                self.assertEqual((outside.stat().st_dev, outside.stat().st_ino),
                                 (before.st_dev, before.st_ino))
                self.assertEqual(destination.read_bytes(), source.read_bytes())
                self.assertFalse(os.path.samefile(source, destination))
                self.assertEqual(sorted(p.name for p in export.iterdir()),
                                 [collision, 'slide.pdf'])


    @unittest.skipIf(os.name == 'nt', 'POSIX private staging descriptors')
    def test_private_stage_creation_publication_and_cleanup(self):
        for publish in (False, True):
            for fallback in (False, True):
                for fail in (False, True):
                    with self.subTest(publish=publish, fallback=fallback, fail=fail):
                        base = self.root / f'{publish}-{fallback}-{fail}'
                        export = base / 'cloud_export_v2'
                        export.mkdir(parents=True)
                        source = base / 'source.pdf'
                        source.write_bytes(b'private stage payload')
                        destination = export / 'slide.pdf'
                        os.link(source, destination)
                        real_mkdir, real_open = os.mkdir, os.open
                        real_replace, real_clone = os.replace, sync._clone_or_copy_file
                        stages, opened, copies, replacements = [], [], [], []

                        def mkdir(name, mode=0o777, *, dir_fd=None):
                            result = real_mkdir(name, mode, dir_fd=dir_fd)
                            if str(name).startswith('.ck-stage-'):
                                self.assertEqual(mode, 0o700)
                                self.assertIsInstance(dir_fd, int)
                                stages.append((name, dir_fd))
                            return result

                        def open_stage(name, flags, *args, **kwargs):
                            fd = real_open(name, flags, *args, **kwargs)
                            if str(name).startswith('.ck-stage-'):
                                self.assertEqual(flags, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                                opened.append(fd)
                            if flags & os.O_CREAT:
                                self.assertEqual(kwargs['dir_fd'], opened[-1])
                                self.assertEqual(flags & (os.O_EXCL | os.O_NOFOLLOW),
                                                 os.O_EXCL | os.O_NOFOLLOW)
                            return fd

                        def clone(src, parent, *args, **kwargs):
                            self.assertEqual(parent, opened[-1])
                            info = os.fstat(parent)
                            self.assertEqual(stat.S_IMODE(info.st_mode), 0o700)
                            self.assertEqual(info.st_uid, os.getuid())
                            copies.append(parent)
                            return real_clone(src, parent, *args, **kwargs)

                        def replace(src, dst, *, src_dir_fd, dst_dir_fd):
                            self.assertEqual(src_dir_fd, opened[-1])
                            self.assertEqual(dst_dir_fd, stages[-1][1])
                            self.assertNotEqual(src_dir_fd, dst_dir_fd)
                            self.assertTrue(stat.S_ISREG(os.lstat(src, dir_fd=src_dir_fd).st_mode))
                            replacements.append(True)
                            if fail:
                                raise OSError('injected publication failure')
                            return real_replace(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

                        with mock.patch.object(sync.os, 'mkdir', side_effect=mkdir), \
                                mock.patch.object(sync.os, 'open', side_effect=open_stage), \
                                mock.patch.object(sync.os, 'replace', side_effect=replace), \
                                mock.patch.object(sync, '_clone_or_copy_file', side_effect=clone), \
                                (mock.patch.object(sync.ctypes, 'CDLL', side_effect=AttributeError)
                                 if fallback else nullcontext()):
                            if publish and fail:
                                with self.assertRaises(OSError):
                                    _link_or_copy_file(source, destination)
                            elif publish:
                                _link_or_copy_file(source, destination)
                            else:
                                self.assertEqual(heal_cloud_export_hardlinks(base), 0 if fail else 1)
                        self.assertEqual(len(stages), 1)
                        self.assertEqual(len(copies), 1)
                        self.assertEqual(replacements, [True])
                        self.assertEqual(list(export.iterdir()), [destination])
                        self.assertEqual(destination.read_bytes(), source.read_bytes())
                        self.assertEqual(source.stat().st_nlink, 2 if fail else 1)


if __name__ == '__main__':
    unittest.main()
