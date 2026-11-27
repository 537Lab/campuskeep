"""Fictional source-to-workflow integration and adversarial binding checks."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'src'), str(Path(__file__).resolve().parent)]
from assignment_workflow import AssignmentLinks, requirements, submission_fields
from u2_preview_fixture import U2PreviewFixture


class AssignmentWorkflow(unittest.TestCase):
    def test_unavailable_attachments_do_not_reload_entire_catalog(self):
        from assignment_workflow import attachment_requirements
        with patch('local_files.Catalog', side_effect=AssertionError('unexpected catalog read')):
            self.assertEqual(attachment_requirements(self.root, {'entries': [
                {'status': 'VERSION_NOT_DOWNLOADED', 'filename': 'lesson.pdf'},
                {'status': 'AVAILABLE', 'filename': 'lesson.zip'}]}, 'https://canvas.example.invalid'), [])

    def setUp(self):
        environment = patch.dict(os.environ, {})
        environment.start(); self.addCleanup(environment.stop)
        self.temp = tempfile.TemporaryDirectory(prefix='campuskeep-ui-preview-')
        self.addCleanup(self.temp.cleanup)
        self.denied = []
        def deny(*args, **kwargs):
            self.denied.append(True)
            raise AssertionError('No external or native operations permitted')
        for target in ('socket.socket', 'socket.create_connection', 'subprocess.run', 'subprocess.Popen', 'sync.credential', 'keychain_setup.read', 'sync.API.request'):
            guard = patch(target, side_effect=deny)
            guard.start(); self.addCleanup(guard.stop)
        self.fixture = U2PreviewFixture(Path(__file__).resolve().parents[1], self.temp.name)
        self.root = self.fixture.tasks

    def tearDown(self):
        self.assertEqual(self.denied, [])

    def row(self, rows, suffix):
        return next(row for row in rows if row['key'].endswith(suffix))

    def mutate(self, kind, oid, update, rebuild=True):
        with sqlite3.connect(self.root / 'history.sqlite3') as db:
            body = json.loads(db.execute('select body from objects where kind=? and id=?', (kind, str(oid))).fetchone()[0])
            body.update(update)
            raw = json.dumps(body, sort_keys=True, ensure_ascii=False)
            db.execute('update objects set body=?,hash=? where kind=? and id=?', (raw, hashlib.sha256(raw.encode()).hexdigest(), kind, str(oid)))
        if rebuild:
            from study_portal import build
            with patch('study_portal.now', return_value=dt.datetime.fromisoformat(self.fixture.dataset['clock'])):
                build(self.root)

    def test_bound_requirements_and_materials_preserve_engine(self):
        with patch('workbench_store.time.time', return_value=self.fixture.clock):
            before = self.fixture.store.tasks()
        state = self.fixture.state()
        task = self.row(state['tasks'], '/301')
        work = task['work_entry']
        self.assertEqual(work['status'], 'AVAILABLE')
        self.assertEqual(work['submission']['allowed_extensions'], ['pdf', 'zip'])
        self.assertEqual(work['submission']['allowed_attempts'], 3)
        self.assertIn('studentID_lab2_report.pdf', work['original_text'])
        self.assertIn('Student 与 Enrollment', work['original_text'])
        self.assertEqual(len(work['requirements']['file_count']), 1)
        for category in ('deliverables', 'file_count', 'naming', 'formats'):
            for excerpt in work['requirements'][category]:
                self.assertEqual(excerpt['text'], excerpt['quote'])
                self.assertIn(excerpt['quote'], work['original_text'])
        self.assertEqual(work['attachments']['entries'][0]['file_id'], '201')
        self.assertEqual(work['attachments']['entries'][0]['status'], 'AVAILABLE')
        self.assertEqual(task['related_announcements'][0]['key'], 'course_1/announcements/103')
        # The additive view cannot change any engine completion/deadline fields.
        for original in before:
            projected = next(t for t in state['tasks'] if t['key'] == original['key'])
            self.assertEqual({k: projected[k] for k in original}, original)

    def test_personal_target_never_replaces_related_source_date(self):
        state = self.fixture.state()
        news = self.row(state['news_timeline'], '/104')
        task = self.row(state['tasks'], '/302')
        self.assertEqual(news['related_tasks'][0]['key'], task['key'])
        date = news['related_deadlines'][0]
        self.assertEqual(date['due_at'], task['source_due_at'])
        self.assertNotEqual(date['due_at'], task['due_at'])
        self.assertEqual(date['personal_due'], task['personal_due'])
        self.assertFalse(date['deadline_authoritative'])
        self.assertEqual(date['due_basis'], task['source_due_basis'])
        unlinked = self.row(state['news_timeline'], '/101')
        self.assertEqual(unlinked['related_deadlines'], [])

    def test_available_undated_link_does_not_promote_unlock_to_ddl(self):
        self.mutate('announcements', 102, {'message': '<p>下周二 23:59。<a href="/courses/2/assignments/303">原型评审准备</a></p>'})
        state = self.fixture.state()
        notice = self.row(state['news_timeline'], '/102')
        task = self.row(state['tasks'], '/303')
        self.assertIsNotNone(task['source_unlock_at'])
        self.assertIsNone(task['source_due_at'])
        self.assertEqual(notice['related_tasks'][0]['key'], task['key'])
        self.assertEqual(notice['related_deadlines'], [])

    def test_link_parser_rejects_fuzzy_crosscourse_and_external_links(self):
        parser = AssignmentLinks('1', 'https://canvas.example')
        parser.feed('实验二 /courses/1/assignments/301 ' + ''.join('<a href="' + href + '">实验二</a>' for href in (
            'https://evil.example/courses/1/assignments/301', '/courses/2/assignments/301',
            '//canvas.example/courses/1/assignments/301', '/unrelated/courses/1/assignments/301',
            'https://canvas.example@evil.example/courses/1/assignments/301', '/courses/1/assignments/301/extra')))
        self.assertEqual(parser.keys, set())
        parser.feed('<a href="https://canvas.example/courses/1/assignments/301">x</a>')
        self.assertEqual(parser.keys, {'course_1/assignments/301'})

    def test_raw_drift_breaks_requirement_and_relation_bindings(self):
        self.mutate('assignments', 301, {'description': '<p>提交 9 个文件。</p>'}, rebuild=False)
        state = self.fixture.state()
        task = self.row(state['tasks'], '/301')
        self.assertEqual(task['work_entry']['status'], 'UNAVAILABLE_MAPPING')
        self.assertEqual(task['work_entry']['submission'], {})
        self.assertEqual(self.row(state['news_timeline'], '/103')['related_tasks'], [])
        self.assertEqual(task['local_files']['status'], 'UNAVAILABLE_MAPPING')

    def test_duplicate_or_wrong_course_raw_cannot_join(self):
        self.mutate('assignments', 301, {'course_id': 2})
        state = self.fixture.state()
        self.assertEqual(self.row(state['tasks'], '/301')['work_entry']['status'], 'UNAVAILABLE_MAPPING')
        self.assertEqual(self.row(state['news_timeline'], '/103')['related_tasks'], [])
        with sqlite3.connect(self.root / 'history.sqlite3') as db:
            db.execute("insert into objects select * from objects where kind='announcements' and id='104'")
        self.assertEqual(self.row(self.fixture.state()['news_timeline'], '/104')['related_tasks'], [])

    def test_assignment_change_identity_links_existing_task(self):
        with sqlite3.connect(self.root / 'history.sqlite3') as db:
            after = db.execute("select body from objects where kind='assignments' and id='301'").fetchone()[0]
            before = json.loads(after); before['name'] = '实验二旧名称'
            db.execute('insert into changes values(?,?,?,?,?,?,?)', (self.fixture.dataset['clock'], 'course_1', 'assignments', '301', 'updated', json.dumps(before), after))
        change = self.row(self.fixture.state()['news_timeline'], '/301')
        self.assertEqual(change['related_tasks'], [{'key': 'course_1/assignments/301', 'title': '实验二：设计学生选课数据库', 'source': 'https://canvas.example/courses/1/assignments/301', 'relation': 'exact_assignment_identity'}])

    def test_unknown_requirements_accepted_formats_are_not_required_files(self):
        source = '可以阅读 PDF 或 ZIP 示例。没有要求提前提交。'
        result = requirements(source)
        self.assertFalse(any(result[k] for k in ('deliverables', 'formats', 'file_count', 'naming')))
        self.assertEqual(result['category_status']['file_count'], 'NOT_STATED')
        structured = submission_fields({'allowed_extensions': ['pdf', 'zip'], 'allowed_attempts': True})
        self.assertNotIn('allowed_attempts', structured)
        self.assertEqual(requirements('上传报告。')['file_count'], [])
        self.assertEqual(requirements('如果需要，提交 2 个文件。')['file_count'], [])
        for source in ('不要命名为 report.pdf。', '不必提交 2 个文件。', '可以提交 2 个文件。', '建议上传 PDF 文件。', '已提交 2 个文件。', 'Do not submit 2 files.'):
            result = requirements(source)
            self.assertFalse(any(result[k] for k in ('deliverables', 'formats', 'file_count', 'naming')), source)

    def test_prohibition_counterexamples_abstain(self):
        sources = ['请勿上传 PDF 文件。', '禁止提交 ZIP 文件。']
        sources += [word + '提交 2 个文件，文件命名为 report.pdf。' for word in ('勿', '禁止', '不可', '不得', '不能', '不应', '无需', '无须', '不必', '不准')]
        sources += [word + ' upload 2 files named report.pdf.' for word in ("Do not", "Don't", "Mustn't", "Shouldn't", "Cannot", "Can't", "May", "Could", "Mustn’t", "Shouldn’t", "Can’t")]
        for source in sources:
            with self.subTest(source=source):
                result = requirements(source)
                self.assertFalse(any(result[k] for k in ('deliverables', 'formats', 'file_count', 'naming')))

    def test_original_external_links_are_unverified_and_signed_links_omitted(self):
        links = ('https://reference.example/materials', 'https://reference.example/file?token=secret',
                 'https://secret@reference.example/file', 'javascript:alert(1)',
                 'https://reference.example/signed/private', 'https://reference.example/' + 'a' * 64,
                 '/courses/1/files/201')
        body = '<p>提交 PDF 文件。</p>' + ''.join('<a href="' + link + '">原文参考</a>' for link in links)
        self.mutate('assignments', 301, {'description': body})
        work = self.row(self.fixture.state()['tasks'], '/301')['work_entry']
        self.assertEqual(work['source_links'], [{'href': links[0], 'label': '原文参考', 'status': 'ORIGINAL_LINK_UNVERIFIED', 'relation': 'original_link_unverified'},
            {'href':'https://canvas.example/courses/1/files/201', 'label':'原文参考', 'status':'ORIGINAL_CANVAS_FILE_LINK', 'relation':'explicit_source_link_only'}])
        self.assertEqual(work['attachments']['entries'][0]['file_id'], '201')

    def test_malformed_source_content_abstains_and_original_is_inert(self):
        self.mutate('assignments', 301, {'description': {'unexpected': 'submit 2 files'}})
        self.assertEqual(self.row(self.fixture.state()['tasks'], '/301')['work_entry']['status'], 'UNAVAILABLE_MAPPING')
        self.mutate('announcements', 103, {'message': ['<a href="/courses/1/assignments/301">x</a>']})
        self.assertEqual(self.row(self.fixture.state()['news_timeline'], '/103')['related_tasks'], [])
        self.mutate('assignments', 301, {'description': '<script>alert("never execute")</script><p>提交 PDF 文件。</p><style>body{color:red}</style>'})
        text = self.row(self.fixture.state()['tasks'], '/301')['work_entry']['original_text']
        self.assertNotIn('alert', text)
        self.assertNotIn('color:red', text)
        self.assertIn('提交 PDF 文件', text)

    def test_preview_actions_verify_bytes_and_never_dispatch_native(self):
        entry = self.fixture.state()['local_files']['entries'][0]
        for action in ('open_local_file', 'reveal_local_file', 'copy_local_file'):
            result = self.fixture.action({'action': action, 'key': entry['key']})
            self.assertTrue(result['simulated'])
            self.assertEqual(result['status'], 'SIMULATED_VERIFIED_FILE')
        with self.assertRaises(ValueError):
            self.fixture.action({'action': 'open_local_file', 'key': entry['key'], 'path': '/etc/passwd'})
        with sqlite3.connect(self.root / 'history.sqlite3') as db:
            path = db.execute('select path from downloads').fetchone()[0]
        Path(path).write_bytes(b'changed fixture')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.fixture.action({'action': 'open_local_file', 'key': entry['key']})
        with self.assertRaises(ValueError):
            self.fixture.action({'action': 'open_local_file', 'key': '/etc/passwd'})


if __name__ == '__main__':
    unittest.main()
