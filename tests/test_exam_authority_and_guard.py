import unittest

from src.exam_authority import build_exam_authority
from src.submission_guard import build_submission_guards, check_submission_candidate


class SubmissionGuardTests(unittest.TestCase):
    def test_entries_scoped_by_course_and_assignment(self):
        def item(i, title, course='course_1'):
            return dict(key=f'{course}/assignments/{i}', scope=course, title=title,
                        assessment={'submission_types': ['online_upload'], 'allowed_extensions': ['.PDF']})
        main = dict(item(1, 'HW 1'), text='提交前检查。文件命名为 学号_HW1.pdf。', unlock_at='2026-12-01', due_at='2026-12-03')
        entries = build_submission_guards([main, item(2, 'HW 1 (Backup Submission)'),
                                           item(3, 'HW 1 - 自动计分汇总项'), item(4, 'HW 10'),
                                           item(5, 'HW 1', 'course_2')])[main['key']]
        self.assertEqual([e['role'] for e in entries], ['main', 'backup', 'summary'])
        self.assertEqual(entries[0]['unlock_at'], main['unlock_at'])
        self.assertEqual(entries[0]['due_at'], main['due_at'])
        self.assertEqual(entries[0]['naming'], ['文件命名为 学号_HW1.pdf'])
        self.assertEqual(entries[0]['allowed_extensions'], ['pdf'])
        self.assertIsNone(entries[1]['due_at'])

    def test_file_checks_are_independent(self):
        task = {'assessment': {'allowed_extensions': ['PDF', '.tar.gz']}}
        result = check_submission_candidate(task, 'Problem_Set.exe', 0)
        self.assertFalse(result['ok'])
        self.assertEqual(len(result['warnings']), 3)
        for name in ('questions', 'Prompt', 'assignment_spec', 'problem-set'):
            with self.subTest(name=name):
                self.assertIn('题目原件', check_submission_candidate(task, name + '.pdf', 1)['warnings'][0])
        for name in ('questions_SOLUTION.PDF', 'prompt_answer.tar.gz', 'assignment_spec_submission.pdf'):
            self.assertTrue(check_submission_candidate(task, name, 2)['ok'])
        self.assertTrue(check_submission_candidate({}, 'report', 1)['ok'])
        self.assertFalse(check_submission_candidate(task, 'report.pdf.exe', 1)['ok'])

    def test_independent_formats_and_ambiguous_upload_entries(self):
        rows = [dict(key=f'course_9/assignments/{i}', title='Lab 1', text='File name: id.zip',
                     assessment={'allowed_extensions': [ext]}) for i, ext in enumerate(['pdf', 'zip'])]
        entries = build_submission_guards(rows)[rows[0]['key']]
        self.assertEqual([e['role'] for e in entries], ['upload', 'upload'])
        self.assertTrue(check_submission_candidate(entries[0], 'id.PDF', 20)['ok'])
        self.assertFalse(check_submission_candidate(entries[1], 'id.PDF', 20)['ok'])
        self.assertEqual(entries[1]['naming'], ['File name: id.zip'])

    def test_role_requires_evidence(self):
        rows = [dict(key=f'course_8/assignments/{i}', title=title) for i, title in enumerate(
            ['项目 2 主提交入口', '项目 2 备用入口', '项目 2 成绩汇总', 'Write a summary', '自动评分练习'])]
        guards = build_submission_guards(rows)
        self.assertEqual([e['role'] for e in guards[rows[1]['key']]], ['main', 'backup', 'summary'])
        for row in rows[3:]:
            self.assertEqual(guards[row['key']][0]['role'], 'unknown')

    def test_each_individual_block(self):
        for file, size, expected in [('ok.pdf', 0, '0 字节'), ('report', 1, '扩展名'), ('questions.pdf', 1, '题目原件')]:
            result = check_submission_candidate({'allowed_extensions': ['pdf']}, file, size)
            self.assertFalse(result['ok'])
            self.assertEqual(len(result['warnings']), 1)
            self.assertIn(expected, result['warnings'][0])


class ExamAuthorityTests(unittest.TestCase):
    def source(self, text, title='期末考试', kind='announcements', oid='1', **extra):
        row = dict(scope='course_1', kind=kind, key=f'course_1/{kind}/{oid}', title=title,
                   text=text, last_seen='2026-12-10T03:00:00Z')
        return dict(row, **extra)

    def test_multi_source_rules_keep_exact_evidence(self):
        notice = self.source('半开卷，最多 2 张双面 A4，禁止使用可编程计算器。')
        assignment = self.source('期末考试占总成绩 60%，平时作业占比 40%。', '评分细则', 'assignments')
        event = self.source('考场：理科楼 301', 'Final exam', 'calendar_events',
                            start_at='2026-12-20T09:00:00+08:00', end_at='2026-12-20T11:00:00+08:00')
        rules = build_exam_authority([notice, event, assignment])['course_1']
        fields = {r['field']: r['versions'][0] for r in rules}
        self.assertEqual({k: f['value'] for k, f in fields.items()}, {
            'mode': '半开卷', 'a4': '最多 2 张双面 A4', 'calculator': '禁止使用可编程计算器',
            'final_weight': '60%', 'assignment_weight': '40%', 'location': '理科楼 301',
            'schedule': event['start_at'] + ' – ' + event['end_at']})
        for field, fact in fields.items():
            source = assignment if field.endswith('weight') else event if field in ('schedule', 'location') else notice
            self.assertEqual(fact['source_key'], source['key'])
            self.assertEqual(fact['source_title'], source['title'])
            self.assertEqual(fact['observed_at'], source['last_seen'])

    def test_time_order_normalizes_offsets_and_deduplicates(self):
        old = self.source('1 张 A4 单面', last_seen='2026-12-10T10:00:00+08:00')
        new = self.source('2 张双面 A4', oid='2')
        duplicate = dict(new, last_seen='2026-12-10T04:00:00Z')
        rules = build_exam_authority([new, duplicate, old])['course_1']
        self.assertFalse(rules[0]['conflict'])
        versions = rules[0]['versions']
        self.assertEqual([f['value'] for f in versions], ['1 张 A4 单面', '2 张双面 A4'])
        self.assertEqual(versions[-1]['observed_at'], duplicate['last_seen'])
        self.assertEqual(versions[0]['source_key'], old['key'])

    def test_same_scan_publication_order_or_unresolved_conflict(self):
        a, b = self.source('开卷'), self.source('闭卷', oid='2')
        self.assertTrue(build_exam_authority([a, b])['course_1'][0]['conflict'])
        a['published_at'] = '2026-12-09T00:00:00Z'
        b['published_at'] = '2026-12-08T00:00:00Z'
        rule = build_exam_authority([a, b])['course_1'][0]
        self.assertFalse(rule['conflict'])
        self.assertEqual([v['value'] for v in rule['versions']], ['闭卷', '开卷'])
        self.assertEqual(rule['versions'][0]['observed_at'], b['last_seen'])

    def test_revision_without_current_support_is_not_revived(self):
        old = self.source('闭卷，允许一张A4', historical=True, last_seen='2026-12-01T01:00:00Z')
        new = self.source('开卷', published_at='2026-11-28T01:00:00Z')
        rules = build_exam_authority([new, old])['course_1']
        self.assertEqual([r['field'] for r in rules], ['mode'])
        self.assertEqual([f['value'] for f in rules[0]['versions']], ['闭卷', '开卷'])

    def test_no_evidence_no_defaults(self):
        rows = [self.source('请留意后续通知。', due_at='2027-01-01', brief={'text': '闭卷'}),
                self.source('开卷', last_seen=None, published_at='2026-12-01T12:00:00Z'),
                self.source('开卷', last_seen='invalid'), self.source('开卷', title=''),
                self.source('是否开卷？地点待定。计算器。考试地点：'),
                self.source('考试取消闭卷要求。'), self.source('闭卷', state='deleted'),
                self.source('提交 2 张 A4 报告。', 'Final project', 'assignments'),
                self.source('开卷', kind='manual'), self.source('考试报名截止 12月9日 18:00。'),
                self.source('', 'Final project', 'calendar', start_at='2026-12-09T10:00:00Z')]
        self.assertEqual(build_exam_authority(rows), {})

    def test_exam_and_course_boundaries(self):
        rows = [self.source('闭卷', title='期中考试'), self.source('开卷'),
                self.source('半开卷', scope='course_2', key='course_2/announcements/1')]
        cards = build_exam_authority(rows)
        self.assertEqual({r['exam']: r['versions'][0]['value'] for r in cards['course_1']},
                         {'期中': '闭卷', '期末': '开卷'})
        self.assertEqual(cards['course_2'][0]['versions'][0]['value'], '半开卷')

    def test_schedule_in_text_and_english_policy(self):
        item = self.source('Final exam: closed-book. Two double-sided A4 sheets. No calculators allowed. '
                           '2026-12-22 09:00–11:00, Venue: LT 2.', 'Course notice')
        fields = {r['field']: r['versions'][0]['value'] for r in build_exam_authority([item])['course_1']}
        self.assertEqual(fields, dict(mode='closed-book', a4='Two double-sided A4 sheets',
                                      calculator='No calculators allowed', date='2026-12-22',
                                      time='09:00–11:00', location='LT 2'))
