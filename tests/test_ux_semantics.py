"""Bounded synthetic submission/date matrix. No live source or credentials."""
import copy
import itertools
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from student_state import submission, iso
from action_priority import project
NOW=1803286800
DAY=86400
class SemanticsTests(unittest.TestCase):
    def observed(self, workflow, due, fresh=True, verified=True, redo=False):
        raw={'id':1,'due_at':iso(due) if due is not None else None,'submission_types':['online_upload'],
             'submission':{'assignment_id':1,'user_id':7,'workflow_state':workflow,'submitted_at':iso(NOW-DAY) if workflow!='unsubmitted' else None,'submission_type':'online_upload','missing':False,'redo_request':redo}}
        proof={'verified':verified,'principal':7,'observed_at':iso(NOW if fresh else NOW-DAY)}
        return submission(raw,proof,NOW)
    def task(self,c,due,**patch):
        return dict(kind='canvas',status='todo',canvas_status=c,source_due=due,deadline_authoritative=True,source_verified=True,source_current=c['current'],canvas_due_state='none' if due is None else 'dated',**patch)
    def test_combination_matrix(self):
        for workflow,due,fresh in itertools.product(('submitted','graded','unsubmitted'),(NOW-DAY,NOW+DAY,None),(True,False)):
            with self.subTest(workflow=workflow,due=due,fresh=fresh):
                c=self.observed(workflow,due,fresh);r=project(self.task(c,due),NOW)
                self.assertEqual(c['current'],fresh)
                if workflow in ('submitted','graded'):
                    self.assertEqual(r['action_class'],'complete');self.assertNotIn('补交',r['next_action']);self.assertEqual(r['next_action_kind'],'review_submission')
                elif due is not None and due<NOW:
                    self.assertEqual(c['label'],'未提交' if fresh else '待核对 · 上次未提交');self.assertEqual(r['action_label'],'截止已过' if fresh else '待核对提交状态');self.assertNotIn('补交',r['next_action'])
                else:self.assertEqual(c['label'],'未提交' if fresh else '待核对 · 上次未提交')
                self.assertEqual(r['action_acceptance'],'unknown')
    def test_submitted_past_due_personal_plan_is_not_overdue_submission(self):
        # Sanitized counterpart of privately observed graded + explicit personal target.
        for workflow in ('submitted','graded'):
            c=self.observed(workflow,NOW-DAY,False)
            t=self.task(c,NOW-DAY,personal_due=NOW-100,personal_progress_explicit=True)
            before=copy.deepcopy(t);r=project(t,NOW)
            self.assertEqual(t,before);self.assertTrue(r['personal_work_remaining'])
            self.assertEqual(r['action_scope'],'personal_plan');self.assertEqual(r['action_class'],'actionable')
            self.assertEqual(r['action_label'],'个人目标已过');self.assertNotIn('acceptance_unconfirmed',r['action_reasons'])
    def test_unknown_evidence_never_becomes_unsubmitted(self):
        c=self.observed('unsubmitted',NOW-DAY,verified=False)
        self.assertEqual(c['state'],'unknown');self.assertNotIn('截止已过',c['label'])
    def test_graded_missing_flag_does_not_erase_positive_receipt(self):
        c=self.observed('graded',NOW-DAY);c.update(missing=True,resolved=False)
        self.assertEqual(project(self.task(c,NOW-DAY),NOW)['action_class'],'complete')
    def test_only_current_explicit_open_and_redo_are_action_signals(self):
        for fresh in (True,False):
            c=self.observed('unsubmitted',NOW-DAY,fresh)
            t=self.task(c,NOW-DAY,source_locked_for_user=False,source_lock_known=True,source_allowed_attempts=-1)
            r=project(t,NOW);self.assertEqual(r['action_acceptance'],'open' if fresh else 'unknown')
            self.assertEqual(r['action_label'],'截止已过' if fresh else '待核对提交状态')
        c=self.observed('graded',NOW-DAY,redo=True);r=project(self.task(c,NOW-DAY),NOW)
        self.assertNotEqual(r['action_class'],'complete');self.assertIn('resubmission_requested',r['action_reasons'])
    def test_unknown_date_not_due_or_unlock(self):
        c=self.observed('unsubmitted',None)
        t=self.task(c,None,source_unlock_at=NOW+DAY);t['deadline_authoritative']=False;t['canvas_due_state']='unavailable'
        r=project(t,NOW);self.assertEqual(r['action_timing'],'scheduled');self.assertIn('date_applicability_unknown',r['action_reasons'])
    def test_receipt_resolved_missing_and_redo_are_independent(self):
        for workflow,has_time,missing,redo in itertools.product(('submitted','pending_review','graded'),(True,False),(True,False),(True,False)):
            raw={'id':1,'due_at':iso(NOW-DAY),'submission_types':['online_upload'],'submission':{'assignment_id':1,'user_id':7,'workflow_state':workflow,'submitted_at':iso(NOW-DAY) if has_time else None,'submission_type':'online_upload','missing':missing,'redo_request':redo}}
            c=submission(raw,{'verified':True,'principal':7,'observed_at':iso(NOW)},NOW)
            t=self.task(c,NOW-DAY,source_locked_for_user=False,source_lock_known=True)
            r=project(t,NOW)
            self.assertNotEqual(c['state'],'unsubmitted')
            if redo:self.assertFalse(c['resolved']);self.assertNotEqual(r['action_class'],'complete');self.assertIn('resubmission_requested',r['action_reasons'])
            elif workflow!='graded' or has_time or not missing:self.assertEqual(r['action_class'],'complete')
            else:self.assertFalse(c['received']);self.assertFalse(c['resolved']);self.assertNotEqual(r['action_class'],'complete');self.assertEqual(r['action_acceptance'],'unknown')
if __name__=='__main__':unittest.main()
