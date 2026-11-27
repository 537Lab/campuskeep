"""Focused requester semantics; synthetic sources only, no transport/credentials."""
import collections
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from sync import Store, packed
from student_state import submission,project_tasks,observations
from desktop_sync import endpoint
from product_experience import priority,project

ORIGIN='https://canvas.example.invalid'
NOW=dt.datetime(2026,10,23,9,tzinfo=dt.timezone.utc).timestamp()
AT=dt.datetime.fromtimestamp(NOW,dt.timezone.utc).isoformat()

def source(**patch):
    return dict(id=1,name='Synthetic assignment',submission_types=['online_upload'],due_at='2026-10-30T12:00:00Z',unlock_at=None,lock_at=None,**patch)

def record(**patch):
    return dict(verified=True,principal=7,observed_at=AT,**patch)

def sub(workflow='unsubmitted',**patch):
    return dict(dict(assignment_id=1,user_id=7,workflow_state=workflow,submitted_at=None,missing=False,late=False),**patch)

class SubmissionTests(unittest.TestCase):
    def test_desktop_requests_requester_submission_and_adjusted_dates(self):
        from urllib.parse import urlsplit,parse_qs
        q=parse_qs(urlsplit(endpoint(1,'assignments')).query)
        self.assertEqual(q['include[]'],['submission'])
        self.assertEqual(q['override_assignment_dates'],['true'])
    def test_absent_record_is_unknown(self):
        result=submission(source(),record(),NOW)
        self.assertEqual(result['state'],'unknown');self.assertIsNone(result['received'])
    def test_identity_mismatch_is_unknown(self):
        result=submission(source(submission=sub(user_id=8)),record(),NOW)
        self.assertEqual(result['state'],'unknown')
    def test_graded_does_not_invent_online_submission(self):
        result=submission(source(submission=sub('graded',graded_at=AT)),record(),NOW)
        self.assertTrue(result['graded']);self.assertFalse(result['received'])
    def test_workflow_graded_does_not_claim_grade_is_visible(self):
        result=submission(source(submission=sub('graded',graded_at=AT)),record(),NOW)
        self.assertEqual(result['grade_visibility'],'not_returned')
        visible=submission(source(submission=sub('graded',score=0,grade='0')),record(),NOW)
        self.assertEqual(visible['grade_visibility'],'visible')
    def test_workflow_not_just_timestamp_establishes_received(self):
        result=submission(source(submission=sub('submitted')),record(),NOW)
        self.assertTrue(result['received']);self.assertEqual(result['state'],'submitted')
    def test_missing_late_are_only_explicit_flags(self):
        result=submission(source(submission=sub()),record(),NOW+3600*24)
        self.assertFalse(result['missing']);self.assertFalse(result['late'])
    def test_external_unsubmitted_is_not_online_missing(self):
        value=source(submission=sub());value['submission_types']=['external_tool']
        self.assertEqual(submission(value,record(),NOW)['state'],'external')
    def test_on_paper_none_do_not_require_online_submission(self):
        for kind in ('on_paper','none'):
            value=source();value['submission_types']=[kind]
            self.assertEqual(submission(value,record(),NOW)['state'],'no_online')
    def test_redo_request_keeps_actionable(self):
        result=submission(source(submission=sub('graded',redo_request=True)),record(),NOW)
        self.assertFalse(result['resolved']);self.assertTrue(result['needs_resubmission'])
    def test_stale_retains_observation_without_current_accusation(self):
        result=submission(source(submission=sub()),record(),NOW+21601)
        self.assertEqual(result['state'],'unsubmitted');self.assertFalse(result['current'])
    def test_failed_attempt_retains_last_known(self):
        result=submission(source(submission=sub('submitted')),record(refresh_incomplete=True),NOW)
        self.assertEqual(result['state'],'submitted');self.assertFalse(result['current'])

class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'data';self.root.mkdir()
        self.store=Store(self.root)
    def tearDown(self):self.store.db.close();self.tmp.cleanup()
    def ingest(self,payload,contract=True):
        self.store.ingest('course_1','assignments',[payload],'synthetic-run',observed_at=AT)
        receipt=lambda path,at:dict(url=ORIGIN+path,status=200,observed_at=at,sha256='a'*64)
        proof={'authenticated_profile_id':7,'confirmed_courses':[1],
               'requests':[receipt('/api/v1/users/self/profile','2026-10-23T08:59:59Z'),receipt(endpoint(1,'assignments'),AT),receipt('/api/v1/users/self/profile','2026-10-23T09:00:01Z')]}
        if contract:proof['assignment_contract']={'version':'rc52','principal_id':7,'principal_stable':True,'submission_included':True,'override_assignment_dates':True}
        self.store.db.execute('create table if not exists rc2_source_evidence(run text,scope text,body text,primary key(run,scope))')
        self.store.db.execute('insert or replace into rc2_source_evidence values(?,?,?)',('synthetic-run','course_1',json.dumps(proof)));self.store.db.commit()
    def task(self):return {'key':'course_1/assignments/1','kind':'canvas','title':'Synthetic','status':'todo','due_epoch':None}
    def test_bound_snapshot_proves_requester_and_preserves_local_state(self):
        self.ingest(source(submission=sub('submitted')))
        state={'status':'doing','note':'Keep original note','personal_due':NOW+1000}
        task=dict(self.task(),**state,personal_due_override=True)
        row=project_tasks(self.root,[task],{task['key']:state},ORIGIN,NOW)[0]
        self.assertEqual(row['status'],'doing');self.assertEqual(row['note'],'Keep original note')
        self.assertEqual(row['inbox_group'],'doing');self.assertTrue(row['deadline_authoritative'])
        self.assertEqual(row['due_epoch'],NOW+1000)
    def test_personal_done_does_not_change_canvas(self):
        self.ingest(source(submission=sub()))
        task=self.task();row=project_tasks(self.root,[task],{task['key']:{'status':'done'}},ORIGIN,NOW)[0]
        self.assertEqual(row['status'],'done');self.assertEqual(row['canvas_status']['state'],'unsubmitted')
    def test_no_contract_cannot_upgrade_old_cache(self):
        self.ingest(source(submission=sub()),False)
        self.assertFalse(observations(self.root,ORIGIN)[self.task()['key']]['verified'])
    def test_tampered_source_cannot_use_old_proof(self):
        self.ingest(source(submission=sub()))
        self.store.db.execute("update objects set body='{}' where kind='assignments'");self.store.db.commit()
        self.assertFalse(observations(self.root,ORIGIN)[self.task()['key']]['verified'])
    def test_null_due_is_no_deadline_not_missing_data(self):
        value=source(submission=sub());value['due_at']=None;self.ingest(value)
        row=project_tasks(self.root,[self.task()],{},ORIGIN,NOW)[0]
        self.assertTrue(row['deadline_authoritative']);self.assertEqual(row['canvas_due_state'],'none');self.assertIsNone(row['due_at'])
    def test_omitted_due_is_unknown_only_for_that_task(self):
        value=source(submission=sub());del value['due_at'];self.ingest(value)
        row=project_tasks(self.root,[self.task()],{},ORIGIN,NOW)[0]
        self.assertFalse(row['deadline_authoritative']);self.assertEqual(row['inbox_group'],'needs')
    def test_old_due_with_fresh_unsubmitted_is_still_obligation(self):
        value=source(submission=sub());value['due_at']='2026-09-10T00:00:00Z';self.ingest(value)
        row=project_tasks(self.root,[self.task()],{},ORIGIN,NOW)[0]
        self.assertEqual(row['inbox_group'],'needs');self.assertFalse(row['canvas_status']['missing'])
        self.assertTrue(row['task_view']['source_obligation'])
    def test_submitted_is_complete_without_personal_done(self):
        self.ingest(source(submission=sub('submitted')))
        row=project_tasks(self.root,[self.task()],{},ORIGIN,NOW)[0]
        self.assertEqual(row['inbox_group'],'complete');self.assertEqual(row['status'],'todo')

class PriorityTests(unittest.TestCase):
    def test_important_is_independent_of_read_and_urgent(self):
        p=priority({'title':'Midterm exam schedule','text':'Please review the exam timetable.','read':True})
        self.assertTrue(p['important']);self.assertIn('exam',p['evidence'].lower())
    def test_user_can_correct_both_directions(self):
        row={'title':'Final exam','text':'Exam timetable'}
        self.assertFalse(priority(row,'normal')['important'])
        self.assertTrue(priority({'title':'Regular notice'},'important')['important'])
    def test_unrelated_registration_is_not_group_signup(self):
        p=priority({'title':'Welcome','text':'Group projects are part of this course. Feel free to register for a Google Colab account.'})
        self.assertNotEqual(p['category'],'小组报名')
    def test_generic_exam_mention_is_not_schedule(self):
        p=priority({'title':'Welcome','text':'Assessment: examination 30%; labs 25%.'})
        self.assertFalse(p['important'])
    def test_action_quote_is_from_original(self):
        text='Please submit the project report by Friday. More information follows.'
        p=priority({'title':'Course project','text':text})
        self.assertTrue(p['important']);self.assertIn(p['actions'][0],text)

class RequirementTests(unittest.TestCase):
    def test_notebook_used_to_export_pdf_is_not_extra_deliverable(self):
        from assignment_workflow import actionable_requirements
        outputs=actionable_requirements('Submit the exported PDF of your completed ipynb file when finished.')['outputs']
        self.assertEqual([o['label'] for o in outputs],['PDF'])
    def test_proposal_retains_explicit_source_condition(self):
        from assignment_workflow import actionable_requirements
        text='For self-directed course projects, please submit your project proposal here.'
        result=actionable_requirements(text)['outputs']
        self.assertEqual(result[0]['condition'],'For self-directed course projects,')
        self.assertEqual(result[0]['evidence'],[text])
    def test_optional_proposal_does_not_become_required_output(self):
        from assignment_workflow import actionable_requirements
        self.assertEqual(actionable_requirements('You may submit an optional proposal.')['outputs'],[])

if __name__=='__main__':unittest.main()
