"""Synthetic offline copy mappings; never an installation or server test."""
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from download_relocation import prepare_download_copy
from local_files import Catalog, version

class RelocationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.source=self.base/'source';self.source.mkdir()
        self.destination=self.base/'copy'
        self.db=sqlite3.connect(self.source/'history.sqlite3');self.addCleanup(self.db.close)
        self.db.executescript('CREATE TABLE objects(scope TEXT,kind TEXT,id TEXT,body TEXT,hash TEXT,last_seen TEXT,state TEXT);CREATE TABLE downloads(scope TEXT,id TEXT,version TEXT,path TEXT,hash TEXT);')
        self.body={'id':7,'size':7,'filename':'Lab.zip','updated_at':'2030-01-01T00:00:00Z'}
        self.revision=version(self.body);self.path=self.source/'courses/course_42/files/7'/self.revision/'Lab.zip';self.path.parent.mkdir(parents=True);self.path.write_bytes(b'fixture')
        raw=json.dumps(self.body,sort_keys=True)
        self.db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?)',('course_42','files','7',raw,hashlib.sha256(raw.encode()).hexdigest(),'2030-01-01T00:00:00Z','visible'))
        self.db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',('course_42','7',self.revision,str(self.path),hashlib.sha256(b'fixture').hexdigest()));self.db.commit()
    def run_copy(self):return prepare_download_copy(self.source,self.destination)
    def first(self):return self.run_copy()['records'][0]
    def test_success_preserves_source_and_catalog_opens_verified_copy(self):
        before=(self.source/'history.sqlite3').read_bytes();info=self.path.stat();result=self.run_copy()
        self.assertEqual(result['counts'],{'VERIFIED_MAPPING':1});self.assertEqual(result['sqlite_integrity'],'ok')
        self.assertEqual((self.source/'history.sqlite3').read_bytes(),before);self.assertEqual(self.path.stat().st_ino,info.st_ino)
        catalog=Catalog(self.destination,'https://canvas.invalid');self.assertEqual(catalog.status,'READY');self.assertEqual(catalog.entries[0]['status'],'AVAILABLE')
        with catalog.open_verified(catalog.entries[0]['key']) as opened:
            self.assertEqual(opened.stream.read(),b'fixture');self.assertNotEqual(opened.path.stat().st_ino,info.st_ino)
        self.assertFalse((self.destination/'SOURCE_GENERATION.json').exists())
    def test_existing_or_nested_destination_refused(self):
        for dest in (self.source,self.source/'nested',self.base):
            with self.assertRaises((ValueError,FileExistsError)):prepare_download_copy(self.source,dest)
    def test_wal_committed_and_uncommitted_rows(self):
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('UPDATE objects SET state=?',('missing',));self.db.commit()
        self.db.execute('DELETE FROM downloads')
        result=self.run_copy();self.assertEqual(result['counts'],{'VERIFIED_MAPPING':1})
        self.assertTrue(Catalog(self.destination,'https://canvas.invalid').entries[0]['retained'])
    def test_missing_file(self):
        self.path.unlink();self.assertEqual(self.first()['classification'],'MISSING')
    def test_wrong_hash_never_rebased(self):
        self.path.write_bytes(b'changed');result=self.first();self.assertEqual(result['classification'],'UNVERIFIABLE')
        catalog=Catalog(self.destination,'https://canvas.invalid');self.assertEqual(catalog.entries[0]['status'],'UNSAFE_PATH')
        with self.assertRaises(ValueError):catalog.resolve(catalog.entries[0]['key'])
    def test_stale_version_without_metadata(self):
        self.db.execute('UPDATE downloads SET version=?',('a'*64,));self.db.commit();self.assertEqual(self.first()['reason'],'metadata_version_missing')
    def test_duplicate_identity_ambiguous(self):
        self.db.execute('INSERT INTO downloads SELECT * FROM downloads');self.db.commit()
        result=self.run_copy();self.assertEqual(result['counts'],{'AMBIGUOUS':2});self.assertEqual(Catalog(self.destination,'https://canvas.invalid').entries[0]['status'],'AMBIGUOUS')
    def test_conflicting_same_version_metadata_ambiguous(self):
        b=dict(self.body,display_name='conflict');raw=json.dumps(b,sort_keys=True)
        self.db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?)',('course_42','module_file_7','7',raw,hashlib.sha256(raw.encode()).hexdigest(),'2030-01-01T00:00:00Z','visible'));self.db.commit();self.assertEqual(self.first()['classification'],'AMBIGUOUS')
    def test_identity_mismatch_and_traversal(self):
        for bad in (str(self.source/'courses/course_99/files/7'/self.revision/'Lab.zip'),str(self.path.parent/'..'/self.revision/'Lab.zip')):
            self.db.execute('UPDATE downloads SET path=?',(bad,));self.db.commit()
            result=self.first();self.assertEqual(result['classification'],'UNSAFE')
            import shutil
            shutil.rmtree(self.destination)
    def test_symlink_file_or_parent_refused(self):
        outside=self.base/'outside';outside.write_bytes(b'fixture');self.path.unlink();self.path.symlink_to(outside)
        self.assertEqual(self.first()['classification'],'UNSAFE')
    def test_hardlink_file_refused(self):
        os.link(self.path,self.base/'alias');self.assertEqual(self.first()['classification'],'UNSAFE')
    def test_copy_budget_is_explicit_failure(self):
        with patch('download_relocation.MAX_FILE_BYTES',1):result=self.first()
        self.assertEqual(result['classification'],'UNVERIFIABLE');self.assertEqual(result['reason'],'copy_resource_limit')
    def test_null_hash_classified_without_crash(self):
        self.db.execute('UPDATE downloads SET hash=NULL');self.db.commit();self.assertEqual(self.first()['reason'],'content_hash_missing')
    def test_database_corruption_does_not_touch_original(self):
        self.db.close();path=self.source/'history.sqlite3';path.write_bytes(b'corrupt')
        with self.assertRaises((sqlite3.Error,ValueError)):self.run_copy()
        self.assertEqual(path.read_bytes(),b'corrupt')
    def test_source_sqlite_is_never_opened(self):
        real=sqlite3.connect
        def connect(path,*args,**kwargs):
            self.assertNotEqual(str(path),str(self.source/'history.sqlite3'))
            return real(path,*args,**kwargs)
        with patch('sqlite3.connect',side_effect=connect):self.assertEqual(self.run_copy()['counts'],{'VERIFIED_MAPPING':1})
    def test_mutation_during_copy_is_not_verified(self):
        import download_relocation
        original=download_relocation._writer
        def writer(root,relative):
            result=original(root,relative);self.path.write_bytes(b'changed');return result
        with patch('download_relocation._writer',side_effect=writer):self.assertEqual(self.first()['classification'],'UNVERIFIABLE')
    def test_oversized_metadata_body_is_not_materialized_or_verified(self):
        self.db.execute('UPDATE objects SET body=zeroblob(?)',(9*1024*1024,));self.db.commit()
        self.assertEqual(self.first()['classification'],'UNVERIFIABLE')
    def test_update_triggers_are_not_a_migration_target(self):
        self.db.execute('CREATE TRIGGER ignore_relocation BEFORE UPDATE ON downloads BEGIN SELECT RAISE(IGNORE); END');self.db.commit()
        with self.assertRaisesRegex(ValueError,'triggers_unsupported'):self.run_copy()

if __name__=='__main__':unittest.main()
