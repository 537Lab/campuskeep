"""v6.12.0 boundary tests: timezone, cross-year exam dates, syllabus rules, update vs conflict, overdue resubmission, and real demo exam authority."""
import datetime as dt
import unittest

import demo_semester
import exam_authority
import tonight_priority


class V612UpgradesTests(unittest.TestCase):
    def test_utc_plus_8_exam_time_is_never_shifted_to_2200(self):
        tz8 = dt.timezone(dt.timedelta(hours=8))
        courses = [{
            'scope': 'course_tz',
            'course_code': 'STAT201',
            'course_name': '概率统计',
            'exam_authority': [
                {'exam': '期末', 'field': 'date', 'conflict': False, 'status': 'single',
                 'versions': [{'value': '2026年12月30日', 'source_title': '期末通知', 'observed_at': '2026-12-20T04:00:00Z'}]},
                {'exam': '期末', 'field': 'time', 'conflict': False, 'status': 'single',
                 'versions': [{'value': '14:00-16:00', 'source_title': '期末通知', 'observed_at': '2026-12-20T04:00:00Z'}]},
            ],
        }]
        res = tonight_priority.build_tonight_priority([], courses, now='2026-12-28T02:00:00Z', tz=tz8)
        self.assertTrue(res['exams'], '应提取出未来考试')
        exam = res['exams'][0]
        self.assertEqual(exam['day'], '2026-12-30')
        self.assertIn('14:00', exam.get('clock', ''))
        self.assertNotIn('22:00', exam.get('clock', ''))

    def test_december_seeing_january_exam_resolves_to_next_year(self):
        tz8 = dt.timezone(dt.timedelta(hours=8))
        ref = dt.datetime(2026, 12, 20, 10, 0, tzinfo=tz8)
        resolved = exam_authority.exam_date('1月8日', ref)
        self.assertEqual(resolved, dt.date(2027, 1, 8))

        courses = [{
            'scope': 'course_ny',
            'course_code': 'MATH204',
            'course_name': '微积分',
            'exam_authority': [
                {'exam': '期末', 'field': 'date', 'conflict': False, 'status': 'single',
                 'versions': [{'value': '1月8日', 'source_title': '期末安排', 'source_at': '2026-12-20T02:00:00Z', 'observed_at': '2026-12-20T02:00:00Z'}]},
            ],
        }]
        res = tonight_priority.build_tonight_priority([], courses, now='2026-12-28T02:00:00Z', tz=tz8)
        self.assertEqual(len(res['exams']), 1)
        self.assertEqual(res['exams'][0]['day'], '2027-01-08')

    def test_syllabus_baseline_updated_by_newer_announcement_is_updated_not_conflict(self):
        tz8 = dt.timezone(dt.timedelta(hours=8))
        items = [
            {
                'key': 'course_101/syllabus',
                'scope': 'course_101',
                'kind': 'syllabus',
                'title': '课程大纲',
                'text': '期末半开卷考试，允许携带 1 张单面 A4 纸。',
                'first_seen': '2026-09-05T02:00:00Z',
                'last_seen': '2026-12-20T02:00:00Z',
            },
            {
                'key': 'course_101/announcements/99',
                'scope': 'course_101',
                'kind': 'announcements',
                'title': '期末考规更新通知',
                'text': '期末半开卷改为可带 1 张双面 A4 纸。',
                'published_at': '2026-12-18T02:00:00Z',
                'last_seen': '2026-12-20T02:00:00Z',
            },
        ]
        cards = exam_authority.build_exam_authority(items, tz=tz8)
        a4_rules = [r for r in cards['course_101'] if r['field'] == 'a4']
        self.assertEqual(len(a4_rules), 1)
        self.assertFalse(a4_rules[0]['conflict'])
        self.assertEqual(a4_rules[0]['status'], 'updated')
        self.assertEqual(len(a4_rules[0]['versions']), 2)
        self.assertIn('双面', a4_rules[0]['versions'][-1]['value'])

    def test_equal_timestamp_contradictory_rules_stay_conflict(self):
        tz8 = dt.timezone(dt.timedelta(hours=8))
        items = [
            {
                'key': 'course_202/announcements/1',
                'scope': 'course_202',
                'kind': 'announcements',
                'title': '通知 A',
                'text': '期末闭卷，禁止携带任何 A4 纸。',
                'published_at': '2026-12-18T02:00:00Z',
                'last_seen': '2026-12-20T02:00:00Z',
            },
            {
                'key': 'course_202/announcements/2',
                'scope': 'course_202',
                'kind': 'announcements',
                'title': '通知 B',
                'text': '期末半开卷，可带 1 张双面 A4 纸。',
                'published_at': '2026-12-18T02:00:00Z',
                'last_seen': '2026-12-20T02:00:00Z',
            },
        ]
        cards = exam_authority.build_exam_authority(items, tz=tz8)
        mode_rule = next(r for r in cards['course_202'] if r['field'] == 'mode')
        self.assertTrue(mode_rule['conflict'])
        self.assertEqual(mode_rule['status'], 'conflict')

    def test_overdue_resubmission_required_is_hoisted_to_top_items(self):
        tasks = [{
            'key': 'course_101/assignments/resub',
            'scope': 'course_101',
            'title': '实验报告 2（需补交修正）',
            'source_due_at': '2026-12-20T12:00:00Z',
            'canvas_status': {'state': 'submitted', 'needs_resubmission': True, 'received': True},
            'status': 'todo',
        }]
        res = tonight_priority.build_tonight_priority(tasks, [], now='2026-12-28T02:00:00Z')
        self.assertTrue(any(item['key'] == 'course_101/assignments/resub' for item in res['top_items']),
                        f'过期重交任务应置顶而非被折叠: {res}')

    def test_demo_semester_uses_real_exam_authority_and_exposes_future_exams(self):
        state = demo_semester.build_synthetic_demo_view()
        courses = state.get('courses') or []
        self.assertTrue(any(c.get('exam_authority') for c in courses))
        statuses = {r.get('status') for c in courses for r in (c.get('exam_authority') or [])}
        self.assertIn('updated', statuses)
        tp = state.get('tonight_priority') or {}
        self.assertTrue(tp.get('exams'), '示例学期应产出顶部考试倒计时横带数据')

    def test_syllabus_holiday_and_weekly_dates_do_not_become_exam_dates(self):
        tz8 = dt.timezone(dt.timedelta(hours=8))
        items = [{
            'key': 'course_cal/syllabus',
            'scope': 'course_cal',
            'kind': 'syllabus',
            'title': '课程大纲',
            'text': '期末考试占 50%，闭卷。\n10月1日 国庆节放假。\n每周三 10:00-12:00 地点：教三 201。',
            'first_seen': '2026-09-01T02:00:00Z',
            'last_seen': '2026-12-20T02:00:00Z',
        }]
        cards = exam_authority.build_exam_authority(items, tz=tz8)
        rules = cards.get('course_cal') or []
        self.assertFalse(any(r['field'] in ('date', 'time', 'location') for r in rules),
                         f'大纲里的放假/普通上课日期时间地点不得误当考试: {rules}')
        self.assertTrue(any(r['field'] == 'mode' and r['versions'][-1]['value'] == '闭卷' for r in rules))

    def test_numbered_exam_1_and_exam_2_stay_separate_exams(self):
        tz8 = dt.timezone(dt.timedelta(hours=8))
        items = [
            {
                'key': 'course_e/cal/1',
                'scope': 'course_e',
                'kind': 'calendar_events',
                'title': 'Exam 1',
                'start_at': '2027-01-05T06:00:00Z',
                'updated_at': '2026-12-10T02:00:00Z',
                'last_seen': '2026-12-20T02:00:00Z',
            },
            {
                'key': 'course_e/cal/2',
                'scope': 'course_e',
                'kind': 'calendar_events',
                'title': 'Exam 2',
                'start_at': '2027-01-15T06:00:00Z',
                'updated_at': '2026-12-18T02:00:00Z',
                'last_seen': '2026-12-20T02:00:00Z',
            },
        ]
        cards = exam_authority.build_exam_authority(items, tz=tz8)
        schedules = [r for r in cards['course_e'] if r['field'] == 'schedule']
        self.assertEqual(len(schedules), 2, f'Exam 1 和 Exam 2 不得合并: {schedules}')
        self.assertTrue(all(r['status'] == 'single' and not r['conflict'] for r in schedules))
        courses = [{'scope': 'course_e', 'course_code': 'CS200', 'course_name': '系统', 'exam_authority': cards['course_e']}]
        res = tonight_priority.build_tonight_priority([], courses, now='2026-12-28T02:00:00Z', tz=tz8)
        self.assertEqual(len(res['exams']), 2)

    def test_generic_exam_word_preserves_final_context_in_title_clause_and_update(self):
        tz8 = dt.timezone(dt.timedelta(hours=8))
        # Case 1: Title says 期末考试安排, body says 考试时间：1月8日 14:00
        items1 = [{
            'key': 'c1/ann/1', 'scope': 'c1', 'kind': 'announcements',
            'title': '期末考试安排', 'text': '考试时间：1月8日 14:00。',
            'published_at': '2026-12-20T02:00:00Z', 'last_seen': '2026-12-20T02:00:00Z',
        }]
        cards1 = exam_authority.build_exam_authority(items1, tz=tz8)
        self.assertTrue(all(r['exam'] == '期末' for r in cards1['c1']), cards1)

        # Case 2: Same sentence mixes 期末考试 and 考试时间
        items2 = [{
            'key': 'c2/ann/1', 'scope': 'c2', 'kind': 'announcements',
            'title': '通知', 'text': '期末考试定于1月8日，考试时间14:00。',
            'published_at': '2026-12-20T02:00:00Z', 'last_seen': '2026-12-20T02:00:00Z',
        }]
        cards2 = exam_authority.build_exam_authority(items2, tz=tz8)
        self.assertTrue(all(r['exam'] == '期末' for r in cards2['c2']), cards2)
        self.assertEqual({r['field'] for r in cards2['c2']}, {'date', 'time'})

        # Case 3: Earlier 期末 date updated by newer notice saying 期末...考试时间改为1月10日
        items3 = [
            {'key': 'c3/ann/1', 'scope': 'c3', 'kind': 'announcements',
             'title': '期末安排', 'text': '期末考试 1月8日 14:00。',
             'published_at': '2026-12-10T02:00:00Z', 'last_seen': '2026-12-20T02:00:00Z'},
            {'key': 'c3/ann/2', 'scope': 'c3', 'kind': 'announcements',
             'title': '期末考期调整', 'text': '考试时间改为1月10日。',
             'published_at': '2026-12-18T02:00:00Z', 'last_seen': '2026-12-20T02:00:00Z'},
        ]
        cards3 = exam_authority.build_exam_authority(items3, tz=tz8)
        date_rules = [r for r in cards3['c3'] if r['field'] == 'date']
        self.assertEqual(len(date_rules), 1, cards3)
        self.assertEqual(date_rules[0]['exam'], '期末')
        self.assertEqual(date_rules[0]['status'], 'updated')


if __name__ == '__main__':
    unittest.main()
