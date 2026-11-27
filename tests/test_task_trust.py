"""Source absence, stale priority and personal reminder boundaries; no network."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from student_state import submission, iso
from action_priority import project
from daily_automation import ReminderLifecycle
from workbench_store import Store

NOW = 1803286800
class TaskTrust(unittest.TestCase):
    def source(self, workflow='unsubmitted', **patch):
        sub = dict(assignment_id=1, user_id=7, workflow_state=workflow,
                   submitted_at=iso(NOW-100) if workflow=='submitted' else None,
                   missing=False, submission_type='online_upload')
        sub.update(patch)
        return dict(id=1, due_at=iso(NOW-100), submission_types=['online_upload'], submission=sub)
    def proof(self, **patch):
        return dict(verified=True, principal=7, observed_at=iso(NOW), **patch)
    def task(self, c):
        return dict(key='course_1/assignments/1', kind='canvas', status='todo',
                    due_epoch=NOW+100000, source_due=NOW-100, canvas_status=c,
                    source_verified=True, deadline_authoritative=True,
                    deadline_actionable=c['current'], source_current=c['current'])
    def test_fresh_and_stale_absence_have_different_claims_and_priority(self):
        raw=self.source(); before=copy.deepcopy(raw)
        fresh=submission(raw,self.proof(),NOW)
        stale=submission(raw,self.proof(),NOW+21601)
        self.assertEqual(fresh['label'],'未提交')
        self.assertEqual(stale['label'],'待核对 · 上次未提交')
        self.assertEqual(project(self.task(fresh),NOW)['action_class'],'overdue')
        p=project(self.task(stale),NOW)
        self.assertEqual(p['action_class'],'actionable')
        self.assertEqual(p['action_label'],'待核对提交状态')
        self.assertEqual(p['home_rank'],65)
        self.assertEqual(raw,before)
    def test_partial_failure_retains_positive_receipt_but_downgrades_absence(self):
        for workflow in ('unsubmitted','submitted'):
            c=submission(self.source(workflow),self.proof(refresh_incomplete=True),NOW)
            self.assertFalse(c['current'])
            self.assertEqual(c['state'],workflow)
            self.assertEqual(c['resolved'],workflow=='submitted')
            if workflow=='unsubmitted':self.assertIn('待核对',c['label'])
    def test_timestamp_conflict_and_wrong_identity_remain_unknown(self):
        for patch in (dict(submitted_at=iso(NOW-100)),dict(user_id=8),dict(assignment_id=2)):
            c=submission(self.source(**patch),self.proof(),NOW)
            self.assertEqual(c['state'],'unknown');self.assertIsNone(c['received'])
    def test_no_online_requires_proof_and_does_not_complete_personal_work(self):
        raw=self.source();raw['submission_types']=['on_paper'];raw['submission']=None
        c=submission(raw,dict(verified=False),NOW)
        self.assertEqual(c['state'],'unknown');self.assertFalse(c['resolved'])
        c=submission(raw,self.proof(),NOW)
        self.assertEqual(c['state'],'no_online');self.assertFalse(c['resolved'])
    def test_group_and_external_do_not_invent_receipts(self):
        raw=self.source();raw.update(group_category_id=123)
        c=submission(raw,self.proof(),NOW)
        self.assertTrue(c['group_assignment']);self.assertFalse(c['received'])
        raw['submission_types']=['external_tool']
        self.assertEqual(submission(raw,self.proof(),NOW)['state'],'external')
    def test_stale_source_cannot_schedule_but_personal_target_can(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(Path(tmp));engine=ReminderLifecycle(store,clock=lambda:NOW)
            c=submission(self.source(),self.proof(),NOW+21601)
            t=self.task(c);states={t['key']:{'reminder_offset':'1'}}
            engine.reconcile([t],states)
            self.assertIsNone(t['reminder_at'])
            t['personal_due']=NOW+172800
            engine.reconcile([t],states)
            self.assertEqual(t['reminder_at'],NOW+86400)
            t.pop('personal_due');t['source_current']=True;t['deadline_actionable']=True
            t['canvas_status']['state']='unknown'
            engine.reconcile([t],states);self.assertIsNone(t['reminder_at'])
            t['canvas_status']['state']='unsubmitted'
            engine.reconcile([t],states)
            self.assertEqual(t['reminder_at'],t['due_epoch']-86400)

if __name__=='__main__':unittest.main()
