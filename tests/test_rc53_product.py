"""Bounded synthetic product checks: no live account, transport or credentials."""
import datetime as dt
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from product_experience import priority
from assignment_workflow import OriginalLinks

TZ = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime(2026, 10, 23, 12, tzinfo=TZ).timestamp()
ORIGIN = 'https://canvas.example.invalid'


class NoticeDates(unittest.TestCase):
    def result(self, text='', title='Group registration', published='2026-10-01T09:00:00+08:00', correction=None, **fields):
        return priority(dict(title=title, text=text, source_published_at=published, **fields), correction, NOW, TZ)

    def test_past_event_expires_without_losing_manual_importance(self):
        p=self.result('Please register by October 20th, 2026.')
        self.assertTrue(p['expired']);self.assertFalse(p['important'])
        self.assertEqual(p['event_mentions'][0]['end'],'2026-10-20')
        p=self.result('Please register by October 20th, 2026.', correction='important')
        self.assertTrue(p['important']);self.assertTrue(p['expired']);self.assertFalse(p['automatic'])

    def test_month_first_range_ends_at_last_day(self):
        p=self.result('Please register October 21–25, 2026.')
        self.assertFalse(p['expired']);self.assertTrue(p['important'])
        self.assertEqual(p['event_mentions'][0]['end'],'2026-10-25')

    def test_day_first_range_and_abbreviation(self):
        p=self.result('Please register from 20th–25th Oct. 2026.')
        self.assertTrue(p['important']);self.assertEqual(p['event_mentions'][0]['end'],'2026-10-25')

    def test_cross_month_range(self):
        p=self.result('Please register 6 Oct–2 Nov 2026.')
        self.assertTrue(p['important']);self.assertEqual(p['event_mentions'][0]['start'],'2026-10-06')
        self.assertEqual(p['event_mentions'][0]['end'],'2026-11-02')

    def test_chinese_explicit_range(self):
        p=self.result('请报名，时间为2026年10月20日至25日。')
        self.assertTrue(p['important']);self.assertEqual(p['event_mentions'][0]['end'],'2026-10-25')

    def test_chinese_cross_month_range(self):
        p=self.result('请报名，2026年10月1日至11月2日。')
        self.assertTrue(p['important']);self.assertEqual(p['event_mentions'][0]['end'],'2026-11-02')

    def test_date_only_today_is_not_ended_at_midday(self):
        p=self.result('Please register by October 23, 2026.')
        self.assertTrue(p['important']);self.assertFalse(p['expired'])

    def test_missing_year_uses_publication_not_current_year(self):
        p=self.result('Please register by November 1.',published='2025-10-01T09:00:00+08:00')
        self.assertFalse(p['important']);self.assertTrue(p['expired'])
        self.assertEqual(p['event_mentions'][0]['end'],'2025-11-01')
        self.assertEqual(p['event_mentions'][0]['year_basis'],'SOURCE_PUBLICATION_YEAR')

    def test_new_year_rollover_uses_publication_context(self):
        p=self.result('Please register by January 5.',published='2025-12-20T09:00:00+08:00')
        self.assertEqual(p['event_mentions'][0]['end'],'2026-01-05')

    def test_cross_year_range_with_explicit_final_year(self):
        p=self.result('Please register December 30–January 2, 2027.')
        self.assertTrue(p['important']);self.assertEqual(p['event_mentions'][0]['start'],'2026-12-30')
        self.assertEqual(p['event_mentions'][0]['end'],'2027-01-02')

    def test_missing_or_untrusted_publication_does_not_invent_year(self):
        for publication in (None,'2026-10-01T09:00:00','2035-01-01T00:00:00Z'):
            p=self.result('Please register by October 20.',published=publication)
            self.assertFalse(p['expired']);self.assertTrue(p['date_uncertain']);self.assertEqual(p['event_mentions'],[])

    def test_ambiguous_numeric_or_relative_date_cannot_prove_ended(self):
        for text in ('Please register by 03/04.','Registration opened October 20, 2026; please register next Friday.'):
            p=self.result(text)
            self.assertFalse(p['expired']);self.assertTrue(p['date_uncertain'])

    def test_invalid_calendar_date_abstains(self):
        p=self.result('Please register by February 30, 2026.')
        self.assertFalse(p['expired']);self.assertTrue(p['date_uncertain'])

    def test_extension_keeps_new_future_date(self):
        p=self.result('Registration deadline changed from October 20 to October 30, 2026.')
        self.assertTrue(p['important']);self.assertFalse(p['expired'])

    def test_old_undated_actions_decay_without_asserting_ended(self):
        p=self.result('Please register for your group.')
        self.assertFalse(p['important']);self.assertFalse(p['expired']);self.assertIn('不代表',p['reason'])

    def test_recent_undated_action_remains_and_read_is_independent(self):
        p=self.result('Please register for your group.',published='2026-10-22T09:00:00+08:00',read=True)
        self.assertTrue(p['important']);self.assertFalse(p['expired'])

    def test_title_topic_alone_does_not_establish_importance(self):
        for title in ('Final exam','Course project','Group registration'):
            p=self.result('The slides are available.',title=title,published='2026-10-22T09:00:00+08:00')
            self.assertFalse(p['important'])

    def test_evaluation_is_not_grading_policy(self):
        p=self.result('Please complete the course evaluation by October 30, 2026.',title='Course evaluation')
        self.assertEqual(p['category'],'课程评价问卷');self.assertTrue(p['important'])
        p=self.result('The grading policy has changed.',title='Grading policy',published='2026-10-22T09:00:00+08:00')
        self.assertEqual(p['category'],'课程评分安排');self.assertTrue(p['important'])

    def test_fresh_change_of_old_source_stays_important(self):
        p=self.result('Updated requirements.',title='Assignment',published='2026-08-01T00:00:00Z',change_labels=['作业要求修改'],changed_at='2026-10-23T02:00:00Z')
        self.assertTrue(p['important'])


class SourceFileLinks(unittest.TestCase):
    def links(self, html):
        parser=OriginalLinks(ORIGIN);parser.feed(html);return parser.entries

    def test_explicit_relative_file_link_survives_without_catalog(self):
        rows=self.links('<a href="/files/18/download">Download the <b>starter PDF</b></a>')
        self.assertEqual(rows,[{'href':ORIGIN+'/files/18/download','label':'Download the starter PDF',
                               'status':'ORIGINAL_CANVAS_FILE_LINK','relation':'explicit_source_link_only'}])
        self.assertNotIn('key',rows[0]);self.assertNotIn('version',rows[0])

    def test_same_origin_course_file_preserves_label_without_secret_query(self):
        rows=self.links('<a href="'+ORIGIN+'/courses/4/files/18?verifier=private#preview">Lab handout</a>')
        self.assertEqual(rows[0]['href'],ORIGIN+'/courses/4/files/18');self.assertEqual(rows[0]['label'],'Lab handout')

    def test_dangerous_or_unrecognized_links_are_not_canvas_file_actions(self):
        for href in ('javascript:alert(1)','//evil.invalid/files/18','/other/files/18','https://user@canvas.example.invalid/files/18',ORIGIN+':444/files/18','/files/0','/files/18/../../settings'):
            self.assertEqual(self.links('<a href="'+href+'">File</a>'),[],href)

    def test_query_bearing_external_link_stays_omitted(self):
        self.assertEqual(self.links('<a href="https://external.invalid/files/18?token=private">File</a>'),[])

    def test_duplicates_canonicalize_and_never_create_course_binding(self):
        rows=self.links('<a href="/files/18?download=1">First</a><a href="'+ORIGIN+'/files/18">Second</a>')
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['label'],'First');self.assertNotIn('scope',rows[0])

    def test_work_entry_keeps_source_link_when_catalog_is_unavailable(self):
        import assignment_workflow
        key='course_4/assignments/2'
        source={'body':{'description':'<a href="/files/18">Assignment handout</a>'},'hash':'a'*64,'last_seen':'2026-10-22T00:00:00Z'}
        task={'key':key,'local_files':{'status':'UNAVAILABLE','entries':[]}}
        with patch('assignment_workflow.bound_sources',return_value={key:source}), patch('local_files.Catalog',side_effect=AssertionError('No catalog lookup permitted')):
            assignment_workflow.project('/unused',{key:{}},[task],[],[],ORIGIN)
        work=task['work_entry']
        self.assertEqual(work['source_links'][0]['href'],ORIGIN+'/files/18')
        self.assertEqual(work['source_links'][0]['label'],'Assignment handout')
        self.assertEqual(work['attachments'],{'status':'UNAVAILABLE','entries':[]})
        self.assertEqual(work['attachment_requirements'],[])


if __name__=='__main__':unittest.main()
