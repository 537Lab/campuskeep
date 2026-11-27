"""Synthetic task triage; no Canvas transport, identity or personal data."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from action_priority import project, CLASSES
from student_state import project_tasks

NOW=1803286800
DAY=86400

def task(**patches):
    row=dict(key='course_1/assignments/1',kind='canvas',status='todo',title='Final emergency exam',
             source_due=NOW+DAY,due_epoch=NOW+DAY,deadline_authoritative=True,deadline_actionable=True,
             canvas_due_state='dated',source_lock_at=None,source_unlock_at=None,
             canvas_status={'state':'unsubmitted','current':True,'resolved':False,'missing':False,'observed_at':'synthetic'})
    row.update(patches)
    return row

class ActionPriorityTests(unittest.TestCase):
    def test_six_classes_have_independent_home_visibility(self):
        fixtures=[(task(),'near_deadline'),(task(source_due=NOW-DAY),'overdue'),
                  (task(source_lock_at=NOW-1),'closed'),(task(status='done',canvas_status={'state':'submitted','current':True,'received':True}),'complete'),
                  (task(source_due=None,canvas_due_state='none'),'actionable'),
                  (task(status='archived'),'historical')]
        self.assertEqual(set(expected for _,expected in fixtures),set(CLASSES))
        for row,expected in fixtures:
            with self.subTest(expected=expected):
                result=project(row,NOW)
                self.assertEqual(result['action_class'],expected)
                self.assertEqual(result['home_visible'],expected not in ('complete','historical'))
                self.assertTrue(result['action_reason']);self.assertTrue(result['next_action'])
    def test_overdue_without_lock_never_claims_open(self):
        for lock in (None,NOW+DAY):
            result=project(task(source_due=NOW-100,source_lock_at=lock),NOW)
            self.assertEqual(result['action_class'],'overdue')
            self.assertEqual(result['action_acceptance'],'unknown')
            self.assertEqual(result['action_label'],'截止已过');self.assertIn('acceptance_unconfirmed',result['action_reasons'])
    def test_future_unlock_is_scheduled_even_when_canvas_locked(self):
        result=project(task(source_unlock_at=NOW+DAY,source_locked_for_user=True),NOW)
        self.assertEqual(result['action_class'],'actionable');self.assertEqual(result['action_timing'],'scheduled')
        self.assertEqual(result['next_action_kind'],'prepare_until_open')
    def test_explicit_lock_without_unlock_requests_alternate_handling(self):
        result=project(task(source_locked_for_user=True),NOW)
        self.assertEqual(result['action_class'],'closed');self.assertEqual(result['next_action_kind'],'alternate_handling')
    def test_no_title_urgency_and_future_deadline_not_near(self):
        first=task(source_due=NOW+20*DAY)
        second=dict(first,title='Regular information')
        self.assertEqual(project(first,NOW),project(second,NOW))
        self.assertEqual(project(first,NOW)['action_class'],'actionable')
    def test_current_unsubmitted_cannot_be_hidden_by_age(self):
        row=task(source_due=NOW-31*DAY)
        self.assertTrue(project(row,NOW)['home_visible'])
        for changes in ({'missing':True},{'needs_resubmission':True}):
            row['canvas_status'].update(changes)
            self.assertEqual(project(row,NOW)['action_class'],'overdue')
    def test_old_closed_with_current_obligation_remains_visible(self):
        for due in (NOW-40*DAY,None):
            row=task(source_due=due,source_lock_at=NOW-35*DAY)
            result=project(row,NOW)
            self.assertEqual(result['action_class'],'closed');self.assertTrue(result['home_visible'])
            for signal in ({'missing':True},{'needs_resubmission':True}):
                active=copy.deepcopy(row);active['canvas_status'].update(signal)
                self.assertEqual(project(active,NOW)['action_class'],'closed')
            for status in ('doing','waiting'):
                active=dict(row,status=status)
                self.assertEqual(project(active,NOW)['action_class'],'closed');self.assertTrue(project(active,NOW)['home_visible'])
            self.assertEqual(project(dict(row,personal_due=NOW+DAY),NOW)['action_class'],'closed')
    def test_active_personal_progress_keeps_old_work(self):
        for status in ('doing','waiting'):
            result=project(task(status=status,source_due=NOW-31*DAY),NOW)
            self.assertEqual(result['action_class'],'overdue');self.assertIn('personal_'+status,result['action_reasons'])
    def test_personal_target_does_not_reopen_source_lock(self):
        result=project(task(personal_due=NOW+DAY,source_lock_at=NOW-1),NOW)
        self.assertEqual(result['action_class'],'closed')
    def test_personal_target_has_its_own_authority_when_source_stale(self):
        row=task(personal_due=NOW+DAY,deadline_actionable=False,canvas_status={'state':'unsubmitted','current':False})
        result=project(row,NOW)
        self.assertEqual(result['action_class'],'near_deadline');self.assertEqual(result['action_basis'],'personal')
        self.assertIn('source_not_current',result['action_reasons'])
    def test_stale_source_never_accuses_current_non_submission_or_closure(self):
        row=task(source_due=NOW-DAY,source_lock_at=NOW-1,deadline_actionable=False,
                 canvas_status={'state':'unsubmitted','current':False})
        result=project(row,NOW)
        self.assertEqual(result['action_class'],'actionable');self.assertEqual(result['next_action_kind'],'verify_source')
        self.assertEqual(result['action_acceptance'],'last_observed_closed')
        self.assertEqual(result['action_label'],'待核对提交状态');self.assertEqual(result['action_freshness'],'stale_or_unverified')
    def test_stale_observed_completion_retains_freshness(self):
        result=project(task(canvas_status={'state':'submitted','resolved':True,'current':False}),NOW)
        self.assertEqual(result['action_class'],'complete');self.assertEqual(result['action_freshness'],'stale_or_unverified')
        self.assertEqual(result['action_freshness'],'stale_or_unverified');self.assertEqual(result['next_action_kind'],'review_submission')
    def test_offline_work_is_not_complete_merely_for_no_online_submission(self):
        result=project(task(canvas_status={'state':'no_online','resolved':True,'current':True}),NOW)
        self.assertEqual(result['action_class'],'near_deadline');self.assertEqual(result['next_action_kind'],'check_offline_work')
    def test_external_does_not_claim_unsubmitted(self):
        result=project(task(canvas_status={'state':'external','current':True}),NOW)
        self.assertEqual(result['next_action_kind'],'check_external');self.assertIn('external_tool_status_unknown',result['action_reasons'])
    def test_graded_and_redo_are_distinct(self):
        done=task(canvas_status={'state':'graded','resolved':True,'current':True})
        self.assertEqual(project(done,NOW)['action_class'],'complete')
        done['canvas_status'].update(needs_resubmission=True,resolved=False)
        self.assertEqual(project(done,NOW)['action_class'],'near_deadline')
        self.assertEqual(project(done,NOW)['next_action_kind'],'resubmit')
    def test_personal_completion_and_archive_remain_explicit_choices(self):
        row=task(canvas_status={'state':'graded','resolved':False,'needs_resubmission':True,'current':True})
        self.assertEqual(project(dict(row,status='done'),NOW)['action_class'],'near_deadline')
        self.assertTrue(project(dict(row,status='done'),NOW)['task_view']['source_obligation'])
        self.assertEqual(project(dict(row,status='archived'),NOW)['action_class'],'historical')
    def test_priority_hide_and_snooze_do_not_rewrite_classification(self):
        base=project(task(),NOW)
        important=project(task(),NOW,{'action_priority':'important'})
        self.assertEqual(base['action_class'],important['action_class']);self.assertLess(important['home_rank'],base['home_rank'])
        for state in ({'hide_from_home':True},{'snooze_until':NOW+DAY},{'action_priority':'hidden'}):
            self.assertFalse(project(task(),NOW,state)['home_visible'])
        self.assertFalse(project(task(status='archived'),NOW,{'action_priority':'important'})['home_visible'])
    def test_manual_task_does_not_require_canvas(self):
        for due,expected in ((NOW+DAY,'near_deadline'),(None,'actionable'),(NOW-DAY,'overdue'),(NOW-40*DAY,'overdue')):
            result=project({'kind':'manual','status':'todo','due_epoch':due},NOW)
            self.assertEqual(result['action_class'],expected);self.assertEqual(result['action_freshness'],'current')
    def test_unknown_date_does_not_become_no_deadline_or_urgent(self):
        result=project(task(source_due=None,deadline_authoritative=False,deadline_actionable=False,canvas_due_state='unavailable'),NOW)
        self.assertEqual(result['action_timing'],'date_unknown');self.assertIn('date_applicability_unknown',result['action_reasons'])
    def test_projection_does_not_mutate_input(self):
        row=task();before=copy.deepcopy(row);project(row,NOW)
        self.assertEqual(row,before)

class ProjectionIntegrationTests(unittest.TestCase):
    def test_additive_projection_preserves_existing_inbox_and_state(self):
        from student_state import iso
        raw={'id':1,'submission_types':['online_upload'],'due_at':iso(NOW+DAY),'lock_at':None,'unlock_at':None,
             'submission':{'assignment_id':1,'user_id':7,'workflow_state':'unsubmitted'}}
        record={'raw':raw,'verified':True,'principal':7,'observed_at':iso(NOW),'state':'present'}
        key='course_1/assignments/1'
        state={'status':'doing','personal_due':NOW+100,'action_priority':'important'}
        with patch('student_state.observations',return_value={key:record}):
            row=project_tasks('/unused',[dict(key=key,kind='canvas',title='Synthetic',personal_due=NOW+100)],{key:state},'https://example.invalid',NOW)[0]
        self.assertEqual(row['action_class'],'near_deadline');self.assertEqual(row['inbox_group'],'doing')
        self.assertEqual(row['status'],'doing');self.assertEqual(row['due_epoch'],NOW+100)
        self.assertEqual(row['source_due'],NOW+DAY);self.assertEqual(row['action_priority_override'],'important')
        self.assertTrue(row['source_lock_known']);self.assertTrue(row['deadline_authoritative'])

class ActionInboxIntegrationTests(unittest.TestCase):
    def projected(self,raw_patch=None,state=None,rc53=True,clock=NOW):
        from student_state import iso
        raw={'id':1,'submission_types':['online_upload'],'due_at':iso(NOW+DAY),'lock_at':None,'unlock_at':None,
             'submission':{'assignment_id':1,'user_id':7,'workflow_state':'unsubmitted'}}
        raw.update(raw_patch or {})
        record={'raw':raw,'verified':True,'principal':7,'observed_at':iso(NOW),'state':'present'}
        key='course_1/assignments/1'
        with patch('student_state.observations',return_value={key:record}), patch('student_state.rc53_enabled',return_value=rc53):
            return project_tasks('/unused',[dict(key=key,kind='canvas',title='Synthetic')],{key:state or {}},'https://example.invalid',clock)[0]
    def test_closed_is_needs_not_history(self):
        from student_state import iso
        row=self.projected({'lock_at':iso(NOW-1)})
        self.assertEqual((row['action_class'],row['inbox_group'],row['task_lane']),('closed','needs','schedule'))
    def test_older_overdue_stays_in_needs(self):
        from student_state import iso
        row=self.projected({'due_at':iso(NOW-10*DAY)})
        self.assertEqual((row['action_class'],row['inbox_group']),('overdue','needs'))
    def test_no_online_stays_in_needs(self):
        row=self.projected({'submission_types':['on_paper']})
        self.assertEqual((row['action_class'],row['inbox_group']),('near_deadline','needs'))
    def test_submitted_keeps_explicit_personal_work_in_progress(self):
        sub={'assignment_id':1,'user_id':7,'workflow_state':'submitted'}
        row=self.projected({'submission':sub},{'status':'doing'})
        self.assertEqual((row['action_class'],row['inbox_group'],row['status']),('actionable','doing','doing'))
    def test_historical_and_active_doing_are_consistent(self):
        from student_state import iso
        row=self.projected({'due_at':iso(NOW-31*DAY)})
        self.assertEqual((row['action_class'],row['inbox_group']),('overdue','needs'))
        active=self.projected({'due_at':iso(NOW-10*DAY)},{'status':'doing'})
        self.assertEqual((active['action_class'],active['inbox_group']),('overdue','doing'))
    def test_rc52_compatibility_uses_same_obligation_projection(self):
        from student_state import iso
        closed=self.projected({'lock_at':iso(NOW-1)},rc53=False)
        offline=self.projected({'submission_types':['on_paper']},rc53=False)
        self.assertEqual(closed['inbox_group'],'needs');self.assertEqual(offline['inbox_group'],'needs')
    def test_time_only_expiry_preserves_dates_but_downgrades_obligation(self):
        from student_state import iso
        for changes,expected in (({},'near_deadline'),({'due_at':iso(NOW-DAY)},'overdue'),
                                 ({'lock_at':iso(NOW-1)},'closed')):
            with self.subTest(expected=expected):
                fresh=self.projected(changes,clock=NOW+21600)
                stale=self.projected(changes,clock=NOW+21601)
                self.assertEqual(fresh['action_class'],expected);self.assertEqual(stale['action_class'],'actionable')
                self.assertTrue(fresh['canvas_status']['current']);self.assertFalse(stale['canvas_status']['current'])
                self.assertTrue(stale['deadline_authoritative']);self.assertFalse(stale['deadline_actionable'])
                self.assertEqual(stale['action_basis'],'last_observation');self.assertEqual(stale['next_action_kind'],'verify_source')
                self.assertEqual(stale['action_freshness'],'stale_or_unverified');self.assertIn('source_not_current',stale['action_reasons'])
                self.assertTrue(stale['home_visible']);self.assertEqual(stale['inbox_group'],'needs')
                self.assertGreater(stale['home_rank'],fresh['home_rank'])
                self.assertEqual(stale['action_acceptance'],'last_observed_closed' if expected=='closed' else 'unknown')
    def test_stale_future_unlock_retains_saved_schedule(self):
        from student_state import iso
        row=self.projected({'unlock_at':iso(NOW+2*DAY),'locked_for_user':True},clock=NOW+21601)
        self.assertEqual(row['action_timing'],'scheduled');self.assertEqual(row['action_class'],'actionable')
        self.assertEqual(row['action_acceptance'],'last_observed_scheduled');self.assertEqual(row['next_action_kind'],'verify_source')
    def test_unverified_dates_and_locks_are_not_promoted_by_offline_triage(self):
        row=task(deadline_authoritative=False,deadline_actionable=False,source_verified=False,
                 source_lock_at=NOW-1,canvas_status={'state':'unknown','current':False})
        result=project(row,NOW)
        self.assertEqual(result['action_class'],'actionable');self.assertEqual(result['action_acceptance'],'unknown')
        self.assertIn('date_applicability_unknown',result['action_reasons'])
    def test_rc53_gate_reads_explicit_local_config(self):
        import json,tempfile
        from student_state import rc53_enabled
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'data'
            self.assertFalse(rc53_enabled(root))
            (Path(tmp)/'config.json').write_text(json.dumps({'rc52':True,'rc53':True}))
            self.assertTrue(rc53_enabled(root))
            (Path(tmp)/'config.json').write_text(json.dumps({'rc52':True}))
            self.assertFalse(rc53_enabled(root))

if __name__=='__main__':unittest.main()
