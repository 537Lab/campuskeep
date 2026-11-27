import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(ROOT))

import study_portal
import study_reader


class ReferencedFilesInReadingCenter(unittest.TestCase):
    def test_referenced_zip_appears_in_file_index_and_course_folder_but_not_decks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root/'courses/course_42/files/7001/version/Lab1.zip'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'zip fixture')
            seen = '2035-03-24T00:00:00+00:00'
            body = {'id': 7001, 'filename': 'Lab1.zip', 'display_name': 'Lab1.zip',
                    'size': source.stat().st_size, 'updated_at': seen}
            version_data = {key: body.get(key) for key in
                            ['id', 'updated_at', 'modified_at', 'size', 'filename']}
            version = hashlib.sha256(json.dumps(version_data, ensure_ascii=False,
                sort_keys=True).encode()).hexdigest()

            db = sqlite3.connect(root/'history.sqlite3')
            db.executescript('''
                CREATE TABLE objects(scope TEXT,kind TEXT,id TEXT,body TEXT,hash TEXT,
                    last_seen TEXT,first_missing TEXT,state TEXT,reason TEXT);
                CREATE TABLE endpoints(scope TEXT,name TEXT,status TEXT,checked TEXT,last_success TEXT);
                CREATE TABLE downloads(scope TEXT,id TEXT,version TEXT,path TEXT,hash TEXT);
                CREATE TABLE changes(run TEXT,scope TEXT,kind TEXT,id TEXT,event TEXT,before TEXT,after TEXT);
            ''')
            course = {'id': 42, 'course_code': 'DEMO1002', 'name': 'Synthetic Course',
                      'term': {'name': 'Synthetic Term'}, 'workflow_state': 'available',
                      'enrollments': [{'enrollment_state': 'active'}]}
            rows = [
                ('account', 'known_courses', '42', course),
                ('course_42', 'referenced_file_7001', '7001', body),
            ]
            for scope, kind, object_id, value in rows:
                encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
                db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?)',
                    (scope, kind, object_id, encoded, hashlib.sha256(encoded.encode()).hexdigest(),
                     seen, None, 'visible', 'observed_in_successful_response'))
            db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',
                ('course_42', '7001', version, str(source), hashlib.sha256(source.read_bytes()).hexdigest()))
            db.commit(); db.close()

            study_reader.build(root)

            file_index = (root/'阅读中心/06文件索引.txt').read_text()
            self.assertIn('Lab1.zip', file_index)
            self.assertIn(str(source), file_index)
            course_files = root/'阅读中心/课程文件/DEMO1002'
            links = list(course_files.iterdir())
            self.assertEqual(len(links), 1)
            self.assertTrue(links[0].is_symlink())
            self.assertEqual(links[0].resolve(), source.resolve())

            cloud_index = root/'assistant_shared/FILE_INDEX.md'
            course_index = root/'assistant_shared/files/course_42-001.md'
            self.assertIn('course_42', cloud_index.read_text())
            self.assertIn('Lab1.zip', course_index.read_text())
            self.assertIn('cloud_path=courses/course_42/files/7001/version/Lab1.zip',
                          course_index.read_text())
            self.assertIn('FILE_INDEX.md',
                          (root/'assistant_shared/GPT_START_HERE.md').read_text())

            study_index = json.loads((root/'assistant_shared/STUDY_INDEX.json').read_text())
            self.assertEqual(study_index['decks'], [])

    def test_referenced_file_is_selected_and_deduplicated_with_other_routes(self):
        time = '2035-03-24T00:00:00+00:00'
        ordinary = {'scope': 'course_42', 'kind': 'files', 'id': '7001', 'last_seen': time}
        referenced = {'scope': 'course_42', 'kind': 'referenced_file_7001', 'id': '7001', 'last_seen': time}
        selected = study_portal.file_objects([ordinary, referenced])
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]['kind'], 'referenced_file_7001')


if __name__ == '__main__':
    unittest.main(verbosity=2)
