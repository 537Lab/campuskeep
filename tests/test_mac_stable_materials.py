"""Scoped projection identity checks; only synthetic objects and disposable SQLite."""
import copy
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'src'), str(Path(__file__).resolve().parent)]
import product_experience
from local_files import opaque


def rows_fixture():
    revision = 'a' * 64
    directory: dict = dict(key=opaque('course_1', '7', revision), scope='course_1', file_id='7',
                     version=revision, name='Directory.pdf', filename='original.pdf',
                     status='VERSION_NOT_DOWNLOADED', folder_status='VERIFIED', folder_key='folder-1',
                     reference_sources=[{'key':'course_1/assignments/1','title':'Directory source'}])
    history = dict(directory, name='Historical label.pdf', folder_status='UNKNOWN', folder_key='unknown',
                   reference_sources=[{'key':'course_1/announcements/2','title':'Historical seminar'}])
    return [history, directory]


def project(rows):
    view = {'tasks': [], 'local_files': {'entries': copy.deepcopy(rows), 'folders': [
        {'key':'folder-1','parent_key':'root','name':'Readings'}, {'key':'root','parent_key':None,'name':'Course files'}]}}
    wb = SimpleNamespace(store=SimpleNamespace(setting=lambda key, default=None: default))
    with patch('settings.timezone', return_value='UTC'):
        product_experience.project(wb, view)
    return view['local_files']['entries']


class MaterialProjection(unittest.TestCase):
    def test_directory_and_history_same_exact_file_merge_and_keep_all_sources(self):
        original = rows_fixture()
        rows = project(original)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['folder_key'], 'folder-1')
        self.assertEqual(rows[0]['name'], 'Directory.pdf')
        self.assertEqual({s['key'] for s in rows[0]['reference_sources']},
                         {'course_1/assignments/1','course_1/announcements/2'})
        self.assertEqual({s['name'] for s in rows[0]['source_aliases']}, {'Directory.pdf','Historical label.pdf'})
        self.assertNotIn('source_aliases', original[0])

    def test_different_file_ids_with_same_name_do_not_merge(self):
        a, b = rows_fixture()
        b.update(file_id='8', key=opaque('course_1','8',b['version']), name=a['name'])
        self.assertEqual(len(project([a,b])), 2)

    def test_same_id_across_course_or_group_scopes_does_not_merge(self):
        a, b = rows_fixture()
        for scope in ('course_2', 'group_1'):
            with self.subTest(scope=scope):
                b.update(scope=scope, key=opaque(scope,'7',b['version']))
                self.assertEqual(len(project([a,b])), 2)

    def test_version_and_cache_action_boundaries_do_not_merge(self):
        a, b = rows_fixture()
        b.update(version='b'*64,key=opaque('course_1','7','b'*64),status='AVAILABLE')
        self.assertEqual(len(project([a,b])), 2)
        b.update(version=None,key=opaque('course_1','7','source-link'),metadata_status='SOURCE_LINK_ONLY')
        self.assertEqual(len(project([a,b])), 2)
        b.update(version=a['version'],key=a['key'],status='AVAILABLE')
        self.assertEqual(len(project([a,b])), 2, 'conflicting cache status must not promote a noncached action')

    def test_inconsistent_key_or_verified_folder_is_not_silently_folded(self):
        a, b = rows_fixture()
        b['key']='unrelated-key'
        self.assertEqual(len(project([a,b])), 2)
        a,b=rows_fixture();a.update(folder_status='VERIFIED',folder_key='another-folder')
        self.assertEqual(len(project([a,b])), 2)

    def test_real_catalog_preserves_metadata_observations_and_exact_associations(self):
        from test_local_files import LocalFiles
        f=LocalFiles();f.setUp();self.addCleanup(f.doCleanups)
        f.object('course_42','referenced_file_7','7',f.body)
        f.object('course_42','assignments','2',{'id':2,'description':'<a href="/courses/42/files/7">Historical seminar</a>'})
        before=list(f.db.execute('SELECT scope,kind,id,body,hash,last_seen,state FROM objects ORDER BY kind'))
        catalog=f.catalog()
        projected=project(catalog.entries)
        self.assertEqual(len(projected),1)
        self.assertEqual(projected[0]['status'],'AVAILABLE')
        self.assertEqual(projected[0]['key'],opaque('course_42','7',f.revision))
        self.assertEqual(catalog.resolve(projected[0]['key']),f.path)
        self.assertEqual(len(catalog.sources['course_42/assignments/2']['entries']),1)
        self.assertEqual(before,list(f.db.execute('SELECT scope,kind,id,body,hash,last_seen,state FROM objects ORDER BY kind')))


if __name__ == '__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--fixture':
        print(json.dumps(project(rows_fixture())))
    else:
        unittest.main()
