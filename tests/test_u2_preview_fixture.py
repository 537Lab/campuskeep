"""Real projections from fictional source with external boundaries denied."""
import copy
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
from u2_preview_fixture import U2PreviewFixture


class U2FixtureTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='campuskeep-ui-preview-',dir='/private/tmp')
        self.addCleanup(self.temp.cleanup)
        self.fixture=U2PreviewFixture(Path(__file__).resolve().parents[1],self.temp.name)
        self.source=self.fixture.dataset
    def enable(self,enabled):
        pref=self.fixture.preferences();pref['values']['ai_announcement_enabled']=enabled
        return self.fixture.preferences({'values':pref['values'],'revision':pref['revision']})
    def test_source_to_projection(self):
        rows=self.fixture.state()['news_timeline'];self.assertEqual(len(rows),7)
        for raw in self.source['announcements']:
            row=next(r for r in rows if r['key']==f"course_{raw['course_id']}/announcements/{raw['id']}")
            self.assertEqual(row['title'],raw['title']);self.assertEqual(row['source_published_at'],raw['posted_at'])
            self.assertEqual(row['read'],raw['read'])
        missing=next(r for r in rows if r['key'].endswith('/105'))
        self.assertIsNone(missing['source_published_at']);self.assertIsNotNone(missing['first_seen_at'])
    def test_tasks_preserve_all_semantics(self):
        state=self.fixture.state();rows=state['tasks'];self.assertEqual(len(rows),8)
        self.assertFalse(any(r.get('deadline_authoritative') for r in rows))
        self.assertEqual(len(self.fixture.organizations),0)
        row=next(r for r in rows if r['key'].endswith('/302'))
        self.assertEqual(row['due_basis'],'personal_due_override')
        self.assertNotEqual(row['personal_due'],row['source_due'])
        undated=next(r for r in rows if r['key'].endswith('/303'))
        self.assertIsNone(undated['due_epoch']);self.assertIsNotNone(undated['source_unlock_at'])
        submitted=next(r for r in rows if r['key'].endswith('/305'))
        self.assertEqual(submitted['canvas_submission_value'],'submitted')
        self.fixture.action({'action':'task','key':'manual/reading','patch':{'status':'done'}})
        personal=next(r for r in self.fixture.state()['tasks'] if r['key']=='manual/reading')
        self.assertEqual(personal['completion_basis'],'local_manual')
    def test_optin_cache_off_and_no_task_creation(self):
        request={'key':'course_2/announcements/102','operation':'generate'}
        before=copy.deepcopy(self.fixture.state()['tasks'])
        self.assertEqual(self.fixture.organize(request)['status'],'disabled')
        self.enable(True)
        one=self.fixture.organize(request);two=self.fixture.organize(request)
        self.assertEqual(one['status'],'ready');self.assertEqual(one['content_hash'],two['content_hash'])
        self.assertEqual(two['attempts'],1)
        result=one['result'];body=next(r for r in self.fixture.state()['news_timeline'] if r['key']==request['key'])['text']
        from content_organizer import source_text
        self.assertIn(result['summary'],source_text({'title':'','body':body})['body'])
        self.assertEqual(before,self.fixture.state()['tasks'])
        self.enable(False)
        self.assertFalse(any('ai_organization' in r for r in self.fixture.state()['news_timeline']))
        self.assertEqual(self.fixture.organize(request)['status'],'disabled')
    def test_module_visibility_keeps_source_and_progress(self):
        pref=self.fixture.preferences();pref['values']['module_visibility']['classroom']=True
        self.fixture.preferences({'values':pref['values'],'revision':pref['revision']})
        state=self.fixture.state();self.assertEqual(len(state['tasks']),8)
        pref=self.fixture.preferences();pref['values']['module_visibility']['classroom']=False
        self.fixture.preferences({'values':pref['values'],'revision':pref['revision']})
        self.assertEqual(state['tasks'],self.fixture.state()['tasks'])
        self.assertFalse(self.fixture.preferences()['values']['module_visibility']['classroom'])
    def test_read_and_safe_attachment(self):
        row=next(r for r in self.fixture.state()['news_timeline'] if r['key'].endswith('/101'))
        self.fixture.action({'action':'read_news','key':row['id']})
        self.assertTrue(next(r for r in self.fixture.state()['news_timeline'] if r['key']==row['key'])['read'])
        with self.assertRaises(ValueError):self.fixture.action({'action':'read_news','key':'not-an-event'})
        with self.assertRaises(ValueError):self.fixture.action({'action':'open_local_file','key':'anything'})

if __name__=='__main__':unittest.main()
