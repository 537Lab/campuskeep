"""Synthetic history fixtures only. Source SQLite connection is never used by reader."""
import hashlib
import os
from pathlib import Path
import sqlite3
import struct
import sys
import tempfile
import tracemalloc
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import history_snapshot as hs

class HistorySnapshot(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=self.root/'history.sqlite3'
        self.db=sqlite3.connect(self.path);self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE demo(value TEXT)');self.db.execute("INSERT INTO demo VALUES('committed')");self.db.commit()
    def read(self):
        with hs.history_snapshot(self.root) as c:
            return c.execute('SELECT value FROM demo').fetchall()
    def test_small_query_only_source_unchanged(self):
        before=self.path.read_bytes();real=sqlite3.connect
        def connect(path,*a,**kw):
            self.assertNotEqual(Path(path),self.path);return real(path,*a,**kw)
        with patch('history_snapshot.sqlite3.connect',side_effect=connect):
            with hs.history_snapshot(self.root) as c:
                self.assertEqual(c.execute('SELECT value FROM demo').fetchone(),('committed',))
                with self.assertRaises(sqlite3.OperationalError):c.execute("INSERT INTO demo VALUES('bad')")
        self.assertEqual(self.path.read_bytes(),before)
    def test_124_mib_streamed_database(self):
        self.db.execute('CREATE TABLE payload(data BLOB)')
        self.db.execute('INSERT INTO payload VALUES(zeroblob(?))',(124*1024*1024,));self.db.commit()
        self.assertGreater(self.path.stat().st_size,124*1024*1024)
        sizes=[];real=hs._read_chunk
        def read(fd):
            result=real(fd);sizes.append(len(result));return result
        with patch('history_snapshot._read_chunk',side_effect=read):self.assertEqual(self.read(),[('committed',)])
        self.assertLessEqual(max(sizes),hs.CHUNK_BYTES)
    def test_committed_and_uncommitted_wal(self):
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute("INSERT INTO demo VALUES('wal')");self.db.commit()
        self.db.execute("INSERT INTO demo VALUES('uncommitted')")
        before={p.name:(p.stat().st_mtime_ns,hashlib.sha256(p.read_bytes()).digest()) for p in self.root.iterdir()}
        self.assertEqual(self.read(),[('committed',),('wal',)])
        self.assertEqual(before,{p.name:(p.stat().st_mtime_ns,hashlib.sha256(p.read_bytes()).digest()) for p in self.root.iterdir()})
        self.db.rollback()
    def test_missing_and_corrupt(self):
        self.db.close();self.path.unlink()
        with self.assertRaises(OSError):self.read()
        self.path.write_bytes(b'corrupt')
        with self.assertRaises(sqlite3.DatabaseError):self.read()
    def test_symlink_hardlink_journal(self):
        self.db.close();other=self.root/'other';self.path.rename(other);self.path.symlink_to(other)
        with self.assertRaises(OSError):self.read()
        self.path.unlink();os.link(other,self.path)
        with self.assertRaisesRegex(ValueError,'unsafe'):self.read()
        self.path.unlink();other.rename(self.path)
        (self.root/'history.sqlite3-journal').write_bytes(b'busy')
        with self.assertRaisesRegex(ValueError,'busy'):self.read()
    def test_ancestor_symlink(self):
        alias=self.root/'alias';alias.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(OSError):
            with hs.history_snapshot(alias):pass
    def test_source_replacement_during_copy(self):
        real=hs._read_chunk;changed=False
        def read(fd):
            nonlocal changed
            data=real(fd)
            if not changed:
                changed=True;self.path.rename(self.root/'old');self.path.write_bytes(b'replacement')
            return data
        with patch('history_snapshot._read_chunk',side_effect=read):
            with self.assertRaisesRegex(ValueError,'changed'):self.read()
    def test_digest_revalidation_and_after_query_drift(self):
        real=hs._digest;calls=0
        def digest(*a,**kw):
            nonlocal calls
            calls+=1;value=real(*a,**kw)
            return value+b'changed' if calls==2 else value
        with patch('history_snapshot._digest',side_effect=digest):
            with self.assertRaisesRegex(ValueError,'changed'):self.read()
        with self.assertRaisesRegex(ValueError,'changed'):
            with hs.history_snapshot(self.root) as c:
                c.execute('SELECT value FROM demo').fetchall();(self.root/'history.sqlite3-shm').write_bytes(b'new')
    def test_corrupt_wal_is_not_silently_ignored(self):
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute("INSERT INTO demo VALUES('wal')");self.db.commit()
        wal=self.root/'history.sqlite3-wal'
        with wal.open('r+b') as stream:stream.seek(40);stream.write(b'bad salt')
        with self.assertRaisesRegex(ValueError,'corrupt_wal'):self.read()
    def test_restart_wal_reused_tail_is_valid(self):
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA wal_autocheckpoint=0')
        self.db.execute("INSERT INTO demo VALUES(zeroblob(1048576))");self.db.commit()
        self.db.execute('PRAGMA wal_checkpoint(RESTART)')
        self.db.execute("INSERT INTO demo VALUES('short')");self.db.commit()
        with hs.history_snapshot(self.root) as c:self.assertEqual(c.execute('SELECT count(*) FROM demo').fetchone(),(3,))
    def test_active_commit_salts_cannot_impersonate_old_tail(self):
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA wal_autocheckpoint=0')
        self.db.execute("INSERT INTO demo VALUES('first')");self.db.commit()
        self.db.execute("INSERT INTO demo VALUES('second')");self.db.commit()
        wal=self.root/'history.sqlite3-wal';original=wal.read_bytes();page_size=struct.unpack('>I',original[8:12])[0]
        last=32+((len(original)-32)//(page_size+24)-1)*(page_size+24)
        salt1=struct.unpack('>I',original[16:20])[0]
        for both in (False,True):
            damaged=bytearray(original);damaged[last+8:last+12]=struct.pack('>I',(salt1-1)&0xffffffff)
            if both:damaged[last+12:last+16]=bytes(x^255 for x in original[20:24])
            wal.write_bytes(damaged)
            with self.assertRaisesRegex(ValueError,'corrupt_wal'):self.read()
        wal.write_bytes(original)
    def test_wal_without_valid_stable_index_refuses(self):
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute("INSERT INTO demo VALUES('wal')");self.db.commit()
        shm=self.root/'history.sqlite3-shm';original=shm.read_bytes()
        damaged=bytearray(original);damaged[0]^=1;shm.write_bytes(damaged)
        with self.assertRaisesRegex(ValueError,'corrupt_wal_index'):self.read()
        shm.write_bytes(original);shm.unlink()
        with self.assertRaisesRegex(ValueError,'corrupt_wal_index'):self.read()

    def test_truncated_active_wal_refuses(self):
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute("INSERT INTO demo VALUES('wal')");self.db.commit()
        wal=self.root/'history.sqlite3-wal'
        with wal.open('r+b') as stream:stream.truncate(wal.stat().st_size-1)
        with self.assertRaisesRegex(ValueError,'corrupt_wal'):self.read()
    def test_sql_payload_guard_precedes_python_allocation_and_preserves_fields(self):
        with hs.history_snapshot(self.root) as c:
            tracemalloc.start()
            try:
                with self.assertRaises((ValueError,sqlite3.DataError)):c.execute('SELECT zeroblob(?)',(32*1024*1024,)).fetchone()
                self.assertLess(tracemalloc.get_traced_memory()[1],1024*1024)
            finally:tracemalloc.stop()
            cursor=c.execute('WITH data AS (SELECT ? AS "quoted""name") SELECT "quoted""name",NULL,42,3.5,?,42,42 FROM data',(b'hello',b'bytes'))
            self.assertEqual(cursor.fetchone(),(b'hello',None,42,3.5,b'bytes',42,42))
            self.assertEqual(len(cursor.description),7)
            self.assertEqual(c.execute('PRAGMA quick_check').fetchone(),('ok',))

    def test_wal_drift_after_query(self):
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute("INSERT INTO demo VALUES('wal')");self.db.commit()
        with self.assertRaisesRegex(ValueError,'changed'):
            with hs.history_snapshot(self.root) as c:
                c.execute('SELECT value FROM demo').fetchall()
                self.db.execute("INSERT INTO demo VALUES('later')");self.db.commit()
    def test_backup_reads_private_snapshot_with_bounded_pages(self):
        dest=sqlite3.connect(self.root/'destination.sqlite3');self.addCleanup(dest.close)
        with hs.history_snapshot(self.root) as c:
            calls=[];c.backup(dest,pages=256,progress=lambda *args:calls.append(args))
            self.assertTrue(calls)
            with self.assertRaisesRegex(ValueError,'backup_limit'):c.backup(dest,pages=-1)
        self.assertEqual(dest.execute('SELECT value FROM demo').fetchall(),[('committed',)])

    def test_result_and_sql_limits(self):
        with hs.history_snapshot(self.root) as c:
            with self.assertRaisesRegex(ValueError,'sql_limit'):c.execute('SELECT 1 /*'+'a'*65536+'*/')
            with self.assertRaises((ValueError,sqlite3.DataError)):c.execute('SELECT zeroblob(9000000)').fetchone()
    def test_catalog_filters_unrelated_bodies_and_bounds_relevant_rows(self):
        import local_files
        self.db.executescript('CREATE TABLE objects(scope TEXT,kind TEXT,id TEXT,body TEXT,last_seen TEXT,state TEXT,hash TEXT);CREATE TABLE downloads(scope TEXT,id TEXT,version TEXT,path TEXT,hash TEXT);')
        self.db.execute("INSERT INTO objects VALUES('course_1','pages','2','bad JSON',NULL,'visible','invalid')");self.db.commit()
        self.assertEqual(local_files.snapshot(self.root),([],[]))
        raw='{}';digest=hashlib.sha256(raw.encode()).hexdigest()
        self.db.execute("INSERT INTO objects VALUES('course_1','files','3',?,NULL,'visible',?)",(raw,digest));self.db.commit()
        with patch('local_files.MAX_CATALOG_RECORDS',0):
            with self.assertRaisesRegex(ValueError,'record_limit'):local_files.snapshot(self.root)
        self.db.execute('UPDATE objects SET body=? WHERE kind=?',('x'*(2*1024*1024+1),'files'));self.db.commit()
        with self.assertRaisesRegex(ValueError,'invalid'):local_files.snapshot(self.root)

    def test_resource_limits(self):
        with patch('history_snapshot.MAX_SNAPSHOT_BYTES',1):
            with self.assertRaisesRegex(ValueError,'size_limit'):self.read()
        with patch('history_snapshot.SNAPSHOT_SECONDS',-1):
            with self.assertRaisesRegex(ValueError,'time_limit'):self.read()
        with patch('history_snapshot.shutil.disk_usage',return_value=type('Usage',(),{'free':1})()):
            with self.assertRaisesRegex(ValueError,'disk_limit'):self.read()
        with patch('history_snapshot.QUERY_STEPS',0):
            with self.assertRaises(sqlite3.OperationalError):
                with hs.history_snapshot(self.root) as c:
                    c.execute('WITH RECURSIVE n(v) AS (VALUES(0) UNION ALL SELECT v+1 FROM n WHERE v<100000) SELECT sum(v) FROM n').fetchone()

if __name__=='__main__':unittest.main()
