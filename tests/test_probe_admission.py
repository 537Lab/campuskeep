"""Offline receipt admission and complete Tasks/Reminders path acceptance."""
import copy
import datetime as dt
import json
import os
from pathlib import Path
import unittest
import uuid
from unittest.mock import patch
import assignment_provenance as ap
import deadline_authority
import probe_admission as probe
import study_portal
import test_assignment_provenance as fixture
import test_runtime_freshness as runtime


def evidence(now, due=None):
    course='42';aid='2';principal='901';source='https://canvas.example'
    start=now-dt.timedelta(seconds=20)
    pid=str(uuid.uuid4());session=str(uuid.uuid4());generation='isolated:'+pid
    value={'schema':probe.SCHEMA,'probe_id':pid,'source_run_id':start.isoformat(),
           'source_generation_id':generation,'source_origin':source,'course_id':course,
           'assignment_id':aid,'principal_id':principal,'account_ref':probe.account_ref(source,principal),
           'session_ref':session,'completed_at':(now-dt.timedelta(seconds=1)).isoformat(),'complete':True,'steps':{}}
    raw_values=({'id':901},[{'id':1,'user_id':901,'course_id':42,'course_section_id':81,'type':'StudentEnrollment','enrollment_state':'active'}],
                {'id':2,'course_id':42,'due_at':due if due is not None else (now+dt.timedelta(days=1)).isoformat(),'unlock_at':None,'lock_at':None,'has_overrides':True,'only_visible_to_overrides':True},{'id':901})
    for n,(name,raw) in enumerate(zip(probe.NAMES,raw_values)):
        endpoint=('/api/v1/users/self/profile' if name in ('pre_profile','post_profile') else
                  '/api/v1/courses/42/'+('enrollments' if name=='enrollments' else 'assignments/2'))
        params=({'per_page':100} if name in ('pre_profile','post_profile') else
                {'user_id':'901','state[]':['active'],'per_page':100} if name=='enrollments' else
                {'override_assignment_dates':'true','per_page':100})
        step={'method':'GET','source_origin':source,'endpoint':endpoint,'params':params,'source_run_id':value['source_run_id'],
              'source_generation_id':generation,'session_ref':session,'complete':True,'raw':raw,'raw_hash':ap.sha(raw)}
        step['pages']=[{'requested_at':(start+dt.timedelta(seconds=4*n)).isoformat(),'responded_at':(start+dt.timedelta(seconds=4*n+1)).isoformat(),
                        'status':200,'redirected':False,'tls_verified':True,'final_origin':source,'final_endpoint':endpoint,'final_params':copy.deepcopy(params),'has_next':False}]
        value['steps'][name]=step
    relink(value)
    return value


def relink(e):
    for step in e['steps'].values():step['raw_hash']=ap.sha(step['raw'])
    body=e['steps']['assignment']['raw'];e['raw_object_hash']=ap.sha(body)
    e['normalized']={'course_id':e['course_id'],'assignment_id':e['assignment_id'],'due_at':body.get('due_at'),'due_at_state':ap.due_state(body)}
    e['normalized_hash']=ap.sha(e['normalized'])


class Admission(unittest.TestCase):
    def setUp(self):
        self.h=fixture.AssignmentProvenance();self.h.setUp();self.addCleanup(self.h.doCleanups)
        self.root=self.h.h.root;self.store=self.h.h.store;self.source=self.h.h.source
        self.index,self.item,_=self.h.fetch();self.now=dt.datetime.now(dt.timezone.utc)
        self.private=self.root/'private_probe';self.private.mkdir(mode=0o700);self.path=self.private/'receipt.json'
        self.e=evidence(self.now)
    def import_e(self,e=None):
        self.path.write_text(json.dumps(self.e if e is None else e));self.path.chmod(0o600)
        return probe.admit(self.root,self.path,42,2,'https://canvas.example',self.now)
    def row(self):return self.store.tasks()[0]
    def bridge(self,existing=None):
        h=runtime.RuntimeFreshness();h.store=self.store
        return h.bridge(existing)
    def closed(self,row=None):
        row=row or self.row();self.assertFalse(row['deadline_authoritative']);self.assertEqual(row['deadline_applicability'],'UNKNOWN')
        self.assertEqual(row['bucket'],'review');self.assertEqual(row['reminder_plan'],[])
    def test_success_and_source_snapshot_preservation(self):
        protected={p.name:p.read_bytes() for p in (self.root/'SOURCE_GENERATION.json',self.root/'RUN_RESULT.json')}
        original=self.source.objects('course_42','assignments')[0]
        self.assertEqual(self.import_e()['status'],'VERIFIED');row=self.row()
        self.assertTrue(row['deadline_authoritative']);self.assertEqual(row['deadline_applicability'],'VERIFIED')
        self.assertEqual(ap.instant(row['source_due_at']),ap.instant(self.e['normalized']['due_at']));self.assertEqual(row['recorded_source_due_at'],original['due_at'])
        self.assertEqual(row['due_basis'],'effective_user_due');self.assertNotEqual(row['bucket'],'review');self.assertTrue(row['reminder_plan'])
        self.assertTrue(deadline_authority.native_date_permitted(row,self.root));self.assertFalse(deadline_authority.native_date_permitted(row))
        self.assertEqual(original,self.source.objects('course_42','assignments')[0])
        self.assertEqual(protected,{p.name:p.read_bytes() for p in (self.root/'SOURCE_GENERATION.json',self.root/'RUN_RESULT.json')})
    def test_identity_changes_between_pre_and_post(self):
        self.e['steps']['post_profile']['raw']['id']=902;relink(self.e)
        with self.assertRaisesRegex(ValueError,'identity_continuity'):self.import_e()
        self.closed()
    def test_assignment_course_mismatch(self):
        for field in ('id','course_id'):
            e=copy.deepcopy(self.e);e['steps']['assignment']['raw'][field]=99;relink(e)
            with self.assertRaisesRegex(ValueError,'assignment_course'):self.import_e(e)
        self.closed()
    def test_generation_run_session_mismatch(self):
        for field in ('source_generation_id','source_run_id','session_ref'):
            e=copy.deepcopy(self.e);e['steps']['assignment'][field]='invalid'
            with self.assertRaisesRegex(ValueError,'generation_or_session'):self.import_e(e)
        self.closed()
    def test_stale_observation_and_independent_read_expiry(self):
        self.e=evidence(self.now-dt.timedelta(hours=7))
        with self.assertRaisesRegex(ValueError,'observation_stale'):self.import_e()
        self.e=evidence(self.now);self.import_e()
        with patch('workbench_store.time.time',return_value=(self.now+dt.timedelta(hours=7)).timestamp()):self.closed()
    def test_raw_and_normalized_hash_mismatch(self):
        for field in ('raw_hash','raw_object_hash','normalized_hash'):
            e=copy.deepcopy(self.e)
            if field=='raw_hash':e['steps']['assignment'][field]='0'*64
            else:e[field]='0'*64
            with self.assertRaises(ValueError):self.import_e(e)
        self.closed()
    def test_legacy_no_receipt_and_index_forgery(self):
        self.closed();self.import_e()
        self.source.db.execute('DELETE FROM assignment_receipts');self.source.db.commit()
        self.closed()
        self.item.update(deadline_authoritative=True,deadline_applicability='VERIFIED')
        (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(self.index));self.closed()
    def test_probe_one_assignment_cannot_certify_another(self):
        self.import_e()
        peer=copy.deepcopy(self.h.h.assignment);peer['id']=3
        self.source.ingest('course_42','assignments',[self.h.h.assignment,peer],self.h.job.stamp,observed_at=self.h.h.run)
        study_portal.build(self.root)
        rows=self.store.tasks();other=next(r for r in rows if r['key'].endswith('/3'))
        self.closed(other)
    def test_tasks_overdue_only_after_activation(self):
        self.closed();self.e=evidence(self.now,(self.now-dt.timedelta(minutes=5)).isoformat());self.import_e()
        row=self.row();self.assertTrue(row['deadline_authoritative']);self.assertEqual(row['bucket'],'overdue')
    def test_reminders_only_after_activation(self):
        bridge=self.bridge();bridge.sync();self.assertEqual(bridge.applied,[])
        self.import_e();self.store.edit_task(self.row()['key'],{'native_enabled':True})
        bridge=self.bridge();bridge.sync();self.assertTrue(bridge.applied);self.assertEqual(bridge.applied[0]['due_epoch'],self.row()['due_epoch'])
    def test_failed_activation_clears_only_alarms(self):
        self.import_e();self.source.db.execute('UPDATE endpoints SET status="HTTP_403" WHERE scope="course_42" AND name="assignments"');self.source.db.commit()
        self.closed();row=self.row();old={'key':row['key'],'id':'keep','title':'User title','notes':'User notes','completed':True,'due_epoch':self.now.timestamp()+90000,'alarms':[self.now.timestamp()+3600]}
        bridge=self.bridge([old]);bridge.sync();self.assertEqual(bridge.rows,[dict(old,alarms=[])])
    def test_null_missing_invalid_due_and_manual_separation(self):
        self.e['steps']['assignment']['raw']['due_at']=None;relink(self.e);self.import_e()
        row=self.row();self.assertTrue(row['deadline_authoritative']);self.assertIsNone(row['due_epoch']);self.assertEqual(row['reminder_plan'],[])
        self.store.edit_task(row['key'],{'personal_due':self.now.timestamp()+90000,'status':'doing','note':'Personal'})
        row=self.row();self.assertEqual(row['due_basis'],'personal_due_override');self.assertEqual(row['completion_basis'],'local_manual');self.assertEqual(row['note'],'Personal')
        for due in ('missing','2026-10-06T01:00:00'):
            e=evidence(self.now)
            if due=='missing':e['steps']['assignment']['raw'].pop('due_at')
            else:e['steps']['assignment']['raw']['due_at']=due
            relink(e)
            with self.assertRaisesRegex(ValueError,'due_field'):self.import_e(e)
    def test_portal_rereads_gate_and_never_trusts_index_flag(self):
        before=study_portal.query_news(self.index,root=self.root);self.assertEqual(before['upcoming_total'],0)
        self.import_e();after=study_portal.query_news(self.index,root=self.root)
        self.assertEqual(after['upcoming_total'],1);self.assertTrue(after['upcoming_assignments'][0]['deadline_authoritative'])
        self.source.db.execute('DELETE FROM probe_targets');self.source.db.commit()
        self.assertEqual(study_portal.query_news(self.index,root=self.root)['upcoming_total'],0)
    def test_canonical_change_and_generation_change_revoke(self):
        self.import_e();self.assertTrue(self.row()['deadline_authoritative'])
        self.source.db.execute('UPDATE objects SET hash="changed" WHERE kind="assignments"');self.source.db.commit();self.closed()
    def test_allowlists_redirect_visibility_and_incomplete_rejected(self):
        mutations=[lambda e:e['steps']['pre_profile']['raw'].update(email='secret'),lambda e:e['steps']['assignment']['pages'][0].update(final_origin='https://other.example'),lambda e:e['steps']['enrollments'].update(complete=False),lambda e:e['steps']['assignment']['raw'].update(only_visible_to_overrides='false')]
        for change in mutations:
            e=copy.deepcopy(self.e);change(e);relink(e)
            with self.assertRaises(ValueError):self.import_e(e)
        self.closed()
    def test_canonical_profile_raw_anchor_tamper_revokes(self):
        self.import_e();self.assertTrue(self.row()['deadline_authoritative'])
        path=next((self.root/'raw/account/profile').glob('*.json'));path.write_text('{"id":902}')
        self.closed()

    def test_cli_read_revalidates_cached_authority(self):
        import contextlib, io, sys
        def read():
            output=io.StringIO()
            with patch.object(study_portal,'ROOT',self.root), patch.object(sys,'argv',['study_portal.py','read',self.item['key']]), contextlib.redirect_stdout(output):
                study_portal.main()
            return json.loads(output.getvalue())
        self.item.update(deadline_authoritative=True,deadline_applicability='VERIFIED',deadline_authority={'authoritative':True})
        (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(self.index))
        self.assertFalse(read()['deadline_authoritative'])
        self.import_e();row=read();self.assertTrue(row['deadline_authoritative']);self.assertEqual(row['due_at'],self.e['normalized']['due_at'])

    def test_private_nonregular_evidence_rejected(self):
        self.import_e();self.path.chmod(0o644)
        with self.assertRaisesRegex(ValueError,'permissions'):self.import_e_permission_test()
        self.path.unlink();os.mkfifo(self.path,0o600)
        with self.assertRaises(ValueError):probe.admit(self.root,self.path,42,2,'https://canvas.example',self.now)
    def import_e_permission_test(self):return probe.admit(self.root,self.path,42,2,'https://canvas.example',self.now)

if __name__=='__main__':unittest.main()
