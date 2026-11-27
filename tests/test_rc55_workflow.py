"""Daily actions from explicit source and personal evidence, entirely offline."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from action_priority import project
from daily_driver import DailyDriver
from workbench_store import Store

NOW=1803286800
DAY=86400

def task(**values):
    row=dict(key='course_1/assignments/7',kind='canvas',status='todo',title='Assignment 1',
             source_due=NOW+2*DAY,deadline_authoritative=True,source_verified=True,source_current=True,
             source_lock_known=True,source_lock_at=NOW+7*DAY,source_locked_for_user=False,
             canvas_status=dict(state='unsubmitted',current=True,resolved=False,submission_types=['online_upload'],attempt=0))
    row.update(values)
    return row

class DailyActions(unittest.TestCase):
    def test_open_late_window_requires_positive_requester_evidence(self):
        row=task(source_due=NOW-DAY)
        p=project(row,NOW)
        self.assertEqual((p['action_class'],p['action_acceptance']),('overdue','open'))
        self.assertEqual(p['next_action_kind'],'review_submission_entry')
        self.assertEqual(p['action_label'],'截止已过');self.assertNotIn('补交',p['next_action'])
        for edit in ({'source_lock_known':False},{'source_locked_for_user':None},
                     {'source_current':False},{'source_verified':False},
                     {'source_allowed_attempts':0},{'canvas_status':{'state':'unknown','current':True}}):
            with self.subTest(edit=edit):
                p=project(dict(row,**edit),NOW)
                self.assertNotEqual(p['action_acceptance'],'open')
    def test_closed_task_never_requests_another_online_submission(self):
        p=project(task(source_due=NOW-DAY,source_lock_at=NOW-1),NOW)
        self.assertEqual(p['action_class'],'closed')
        self.assertEqual(p['next_action_kind'],'alternate_handling')
    def test_submitted_personal_target_remains_a_personal_action(self):
        row=task(status='doing',personal_due=NOW+DAY,
                 canvas_status={'state':'submitted','resolved':True,'current':True})
        before=json.dumps(row,sort_keys=True)
        p=project(row,NOW)
        self.assertTrue(p['home_visible']);self.assertTrue(p['personal_work_remaining'])
        self.assertEqual(p['next_action_kind'],'continue_personal_plan')
        self.assertEqual(p['action_basis'],'personal')
        self.assertEqual(json.dumps(row,sort_keys=True),before)
    def test_submitted_without_personal_goal_does_not_inherit_old_due_for_study(self):
        p=project(task(status='doing',source_due=NOW-DAY,
                       canvas_status={'state':'graded','resolved':True,'current':True}),NOW)
        self.assertEqual(p['action_class'],'actionable')
        self.assertNotIn('逾期',p['action_label'])
        self.assertTrue(p['home_visible'])
    def test_completed_submission_alone_exits_home_without_changing_personal_status(self):
        row=task(canvas_status={'state':'submitted','resolved':True,'current':True})
        p=project(row,NOW)
        self.assertEqual(row['status'],'todo');self.assertFalse(p['home_visible'])
    def test_explicit_restore_to_todo_preserves_personal_intent(self):
        p=project(task(personal_progress_explicit=True,
                       canvas_status={'state':'submitted','resolved':True,'current':True}),NOW)
        self.assertEqual(p['action_class'],'actionable')
        self.assertTrue(p['home_visible']);self.assertTrue(p['personal_work_remaining'])
    def test_unknown_submission_is_never_presented_as_unsubmitted(self):
        p=project(task(canvas_status={'state':'unknown','current':True}),NOW)
        self.assertIn('submission_unknown',p['action_reasons'])
        self.assertEqual(p['next_action_kind'],'verify_submission')
        self.assertNotIn('未提交',p['action_reason'])
    def test_stale_source_does_not_replace_a_personal_next_step(self):
        p=project(task(personal_due=NOW+DAY,canvas_status={'state':'unsubmitted','current':False}),NOW)
        self.assertEqual(p['action_basis'],'personal')
        self.assertEqual(p['next_action_kind'],'review_requirements')
    def test_goal_change_completion_and_archive_change_home_immediately(self):
        base=task(personal_due=NOW+20*DAY)
        self.assertEqual(project(base,NOW)['action_class'],'actionable')
        self.assertEqual(project(dict(base,personal_due=NOW+DAY),NOW)['action_class'],'near_deadline')
        done=project(dict(base,status='done'),NOW)
        self.assertTrue(done['home_visible']);self.assertTrue(done['task_view']['source_obligation'])
        self.assertFalse(project(dict(base,status='archived'),NOW)['home_visible'])
        self.assertTrue(project(dict(base,status='archived'),NOW)['task_view']['archived_unresolved'])

if __name__=='__main__':unittest.main()
