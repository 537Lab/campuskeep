"""Synthetic account clocks and complete output gate tests; no external I/O."""
import copy
import datetime as dt
import json
from unittest.mock import patch
import unittest
import assignment_provenance as ap
import deadline_authority as authority
import sync
import study_portal
import test_assignment_provenance as fixture_provenance
Response=fixture_provenance.Response
import test_runtime_freshness as fixture_runtime

class IdentityAuthority(unittest.TestCase):
    def setUp(self):
        self.h=fixture_provenance.AssignmentProvenance();self.h.setUp();self.addCleanup(self.h.doCleanups)
        self.source=self.h.h.source;self.root=self.h.h.root;self.store=self.h.h.store
        self.run=self.h.h.run;self.now=dt.datetime.fromisoformat(self.run)
        # Model a long completed round: independently observed account inputs
        # can expire before newly observed assignments do.
        self.h.job.stamp=(self.now-dt.timedelta(hours=8)).isoformat()
        gen=json.loads((self.root/'SOURCE_GENERATION.json').read_text());gen['valid_run_ids'].append(self.h.job.stamp)
        gen['started_at']=self.h.job.stamp;(self.root/'SOURCE_GENERATION.json').write_text(json.dumps(gen))
        for table in ('objects','observations','observation_times'):
            self.source.db.execute('DELETE FROM '+table+' WHERE scope="account" AND kind="profile"')
        self.source.db.execute('DELETE FROM assignment_bindings')
        self.source.db.commit();self.h.job.profile_request_context=None
        self.members=[dict(id=1,user_id=901,course_id=42,course_section_id=81,type='StudentEnrollment',enrollment_state='active')]
    def account_fetch(self,kind,data,seen=None,responses=None,params=None):
        seen=seen or self.run;replies=list(responses or [Response(data)])
        def request(url):
            r=replies.pop(0)
            if isinstance(r,Exception):raise r
            if r.url is None:r.url=url
            return r
        if params is None and kind=='enrollments':params={'state[]':['active','invited','creation_pending','completed','inactive']}
        with patch.object(self.h.api,'request',side_effect=request),patch.object(sync,'now',return_value=seen),patch.object(sync,'ensure_awake'),patch.object(self.h.job,'progress'),patch.object(self.h.job,'discover_referenced_files'):
            return self.h.job.fetch('account',kind,'users/self/'+kind,params)
    def seed(self,profile_age=0,enrollment_age=0,members=None):
        self.account_fetch('profile',{'id':901},(self.now-dt.timedelta(hours=profile_age)).isoformat())
        self.account_fetch('enrollments',self.members if members is None else members,(self.now-dt.timedelta(hours=enrollment_age)).isoformat())
        return self.h.fetch()[2]
    def task(self):return self.store.tasks()[0]
    def context(self):return self.task()['deadline_authority']
    def assert_closed(self,row):
        self.assertFalse(row['deadline_authoritative']);self.assertFalse(row['deadline_actionable'])
        self.assertEqual(row['deadline_applicability'],'UNKNOWN');self.assertEqual(row['bucket'],'review')
        self.assertEqual(row['reminder_plan'],[]);self.assertFalse(authority.native_date_permitted(row))
    def bridge(self,existing=None):
        h=fixture_runtime.RuntimeFreshness();h.store=self.store
        return h.bridge(existing)
    def test_all_local_inputs_current_but_deployment_still_unverified(self):
        row=self.seed();g=row['deadline_authority']
        self.assertEqual(g['identity']['status'],'CURRENT');self.assertEqual(g['enrollment']['status'],'CURRENT')
        self.assertTrue(g['enrollment']['active_student_membership']);self.assertTrue(g['offline_inputs_current'])
        self.assertIn('deployment_acceptance_unverified',g['blockers']);self.assert_closed(row)
        self.assertEqual(g['group_membership']['status'],'UNKNOWN')
    def test_stale_identity_fresh_assignment(self):
        row=self.seed(profile_age=7);self.assertEqual(row['source_trust'],'CURRENT')
        self.assertEqual(row['identity_freshness']['status'],'STALE');self.assertEqual(row['enrollment_freshness']['status'],'CURRENT')
        self.assert_closed(row)
    def test_stale_enrollment_fresh_identity_and_assignment(self):
        row=self.seed(profile_age=7,enrollment_age=7)
        # Refresh only profile in the same synthetic run; enrollment's principal
        # context must be reacquired to be current, never inferred from new profile.
        self.assertEqual(row['enrollment_freshness']['status'],'STALE');self.assert_closed(row)
        self.account_fetch('profile',{'id':901});self.h.fetch()
        row=self.task();self.assertEqual(row['identity_freshness']['status'],'CURRENT')
        self.assertEqual(row['enrollment_freshness']['status'],'STALE');self.assert_closed(row)
    def test_exact_six_hour_age_and_expiry_without_index_rebuild(self):
        self.seed()
        for seconds,expected in ((21600,'CURRENT'),(21601,'STALE')):
            with patch('workbench_store.time.time',return_value=self.now.timestamp()+seconds):row=self.task()
            self.assertEqual(row['identity_freshness']['status'],expected);self.assertEqual(row['enrollment_freshness']['status'],expected)
            self.assert_closed(row)
    def test_missing_membership_and_nonstudent_or_inactive_are_unknown(self):
        for members in ([],[dict(self.members[0],course_id=99)],[dict(self.members[0],type='TeacherEnrollment')],[dict(self.members[0],enrollment_state='invited')],[dict(self.members[0],course_section_id=None)]):
            row=self.seed(members=members);self.assertEqual(row['enrollment_freshness']['status'],'UNKNOWN');self.assert_closed(row)
    def test_foreign_user_and_duplicate_members_fail_closed(self):
        for members in ([dict(self.members[0],user_id=902)],self.members*2):
            row=self.seed(members=members);self.assertEqual(row['enrollment_freshness']['status'],'DEGRADED');self.assert_closed(row)
    def test_enrollment_failure_preserves_evidence_but_degrades(self):
        self.seed();before=self.source.db.execute('SELECT * FROM identity_receipts WHERE kind="enrollments"').fetchall()
        self.account_fetch('enrollments',None,responses=[sync.Failure('HTTP_403')])
        self.assertEqual(self.source.db.execute('SELECT * FROM identity_receipts WHERE kind="enrollments"').fetchall(),before)
        self.assertEqual(self.context()['enrollment']['status'],'DEGRADED');self.assert_closed(self.task())
    def test_later_page_failure_is_not_complete_empty_membership(self):
        self.seed();link='<https://canvas.example/api/v1/users/self/enrollments?cursor=opaque>; rel="next"'
        self.account_fetch('enrollments',None,responses=[Response(self.members,link),sync.Failure('HTTP_404')])
        self.assertEqual(self.context()['enrollment']['status'],'DEGRADED')
    def test_mismatched_assignment_source_round_is_unknown(self):
        self.seed();newrun=self.run;self.h.job.stamp=newrun
        self.source.db.execute('DELETE FROM assignment_bindings');self.source.db.commit();self.h.fetch()
        self.assertEqual(self.context()['identity']['status'],'UNKNOWN');self.assertEqual(self.context()['enrollment']['status'],'UNKNOWN')
    def test_legacy_no_receipts_never_promoted(self):
        self.seed();self.source.ingest('course_42','assignments',[self.h.h.assignment],self.h.job.stamp,observed_at=self.run)
        self.h.build();row=self.task();self.assertEqual(row['assignment_provenance']['status'],'UNKNOWN');self.assert_closed(row)
    def test_legacy_identity_reobserve_invalidates_receipt(self):
        self.seed();self.source.ingest('account','enrollments',self.members,self.h.job.stamp,observed_at=self.run)
        self.assertEqual(self.context()['enrollment']['status'],'UNKNOWN')
    def test_profile_and_enrollment_raw_tamper_or_symlink_rejected(self):
        self.seed()
        for kind in ('profile','enrollments'):
            digest=self.context()['identity' if kind=='profile' else 'enrollment']['snapshot_hash']
            path=self.root/'raw/account'/kind/(digest+'.json');original=path.read_bytes()
            path.write_text('{}');self.assertNotEqual(self.context()['identity' if kind=='profile' else 'enrollment']['status'],'CURRENT')
            path.unlink();target=self.root/'synthetic-target';target.write_bytes(original);path.symlink_to(target)
            self.assertNotEqual(self.context()['identity' if kind=='profile' else 'enrollment']['status'],'CURRENT')
            path.unlink();path.write_bytes(original)
    def test_identity_receipt_secret_allowlist(self):
        self.account_fetch('profile',{'id':901})
        self.account_fetch('enrollments',self.members,params={'state[]':['active'],'access_token':'synthetic-secret'})
        self.assertEqual(self.source.db.execute('SELECT count(*) FROM identity_receipts WHERE kind="enrollments"').fetchone()[0],0)
        self.assertNotIn('synthetic-secret',json.dumps(self.source.db.execute('SELECT body FROM identity_receipts').fetchall()))
    def test_query_without_active_cannot_certify_returned_active_student(self):
        self.seed()
        self.account_fetch('enrollments',self.members,params={'state[]':['completed']})
        self.assertEqual(self.context()['enrollment']['status'],'DEGRADED')
        self.assertFalse(self.context()['offline_inputs_current']);self.assert_closed(self.task())
    def test_enrollment_redirect_and_changed_client_not_certified(self):
        self.seed();r=Response(self.members);r.url='https://other.example/private-token'
        self.account_fetch('enrollments',self.members,responses=[r]);self.assertEqual(self.context()['enrollment']['status'],'UNKNOWN')
        self.h.job.profile_request_context=(object(),ap.page_metadata('https://canvas.example/api/v1/users/self/profile?per_page=100'),self.run)
        self.account_fetch('enrollments',self.members);self.assertEqual(self.context()['enrollment']['status'],'UNKNOWN')
    def test_index_authority_forgery_cannot_enable_tasks_json_or_reminders(self):
        self.seed();index,item,_=self.h.build();item.update(deadline_authoritative=True,deadline_applicability='VERIFIED',deadline_actionable=True)
        item['deadline_authority']={'authoritative':True,'identity':{'status':'CURRENT'},'enrollment':{'status':'CURRENT'}}
        (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(index));self.assert_closed(self.task())
        result=study_portal.query_news(index,days=7);self.assertEqual(result['upcoming_total'],0)
        self.assertFalse(result['unverified_date_records'][0]['deadline_authoritative'])
        bridge=self.bridge();bridge.sync();self.assertEqual(bridge.applied,[])
    def test_all_current_and_stale_inputs_both_prevent_native_source_date_actions(self):
        for profile_age,enrollment_age in ((0,0),(7,0),(7,7)):
            self.seed(profile_age,enrollment_age);row=self.task()
            self.store.edit_task(row['key'],{'native_enabled':True,'snooze_until':self.now.timestamp()+900})
            bridge=self.bridge();bridge.sync();self.assertEqual(bridge.applied,[])
            old=dict(key=row['key'],id='kept',title='User title',notes='User note',completed=True,due_epoch=self.now.timestamp()+9999,alarms=[self.now.timestamp()+3600])
            bridge=self.bridge([old]);bridge.sync();self.assertEqual(bridge.rows,[dict(old,alarms=[])])
            self.assertEqual(bridge.applied,[dict(key=row['key'],alarms_only=True,allow_create=False,alarm_epochs=[],update_alarms=True)])
    def test_personal_goal_manual_completion_and_manual_reminders_unchanged(self):
        self.seed();row=self.task();goal=self.now.timestamp()+86400
        self.store.edit_task(row['key'],{'personal_due':goal,'status':'doing','native_enabled':True})
        row=self.task();self.assertEqual(row['due_epoch'],goal);self.assertEqual(row['due_basis'],'personal_due_override')
        self.assertFalse(row['deadline_authoritative']);self.assertEqual(row['completion_basis'],'local_manual')
        bridge=self.bridge();bridge.sync();self.assertTrue(any(d['key']==row['key'] and d['due_epoch']==goal for d in bridge.applied))
        key=self.store.add_task({'title':'Synthetic personal','due_at':(self.now+dt.timedelta(days=1)).isoformat()})
        bridge=self.bridge();bridge.sync();self.assertTrue(any(d['key']==key for d in bridge.applied))
        self.store.edit_task(row['key'],{'status':'done'});self.assertEqual(next(t for t in self.store.tasks() if t['key']==row['key'])['status'],'done')
    def test_partial_generation_and_missing_receipt_table_fail_closed(self):
        self.seed()
        for f in ('SOURCE_GENERATION.json','RUN_RESULT.json'):
            d=json.loads((self.root/f).read_text());d['status']='partial_failure';(self.root/f).write_text(json.dumps(d))
        self.assertNotEqual(self.context()['identity']['status'],'CURRENT');self.assert_closed(self.task())
        self.source.db.execute('DROP TABLE identity_receipts');self.source.db.commit()
        self.assertNotEqual(self.context()['enrollment']['status'],'CURRENT')
    def test_transaction_rolls_back_identity_receipt_and_snapshot_rows(self):
        self.seed();tables=('objects','observations','observation_times','identity_receipts')
        before={t:self.source.db.execute('SELECT * FROM '+t).fetchall() for t in tables}
        self.source.db.execute('CREATE TRIGGER reject_identity BEFORE INSERT ON observations BEGIN SELECT RAISE(ABORT,"synthetic"); END')
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):self.account_fetch('enrollments',[dict(self.members[0],id=2)])
        self.assertEqual(before,{t:self.source.db.execute('SELECT * FROM '+t).fetchall() for t in tables})

if __name__=='__main__':unittest.main()
