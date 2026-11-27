"""Reviewed export boundary; all local data and native writes are synthetic."""
import copy
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import reminder_export as export
import reminder_local_candidates as local
import reminder_preferences as preferences
import reminder_policy as policy
from native_reminders import Bridge
from workbench_store import Store
from workbench_server import Workbench
from test_reminder_local_candidates import fixture

class Export(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.index,self.now=fixture(self.root)
        self.store=Store(self.root);self.bridge=Bridge(self.store,'unused')
        self.patch=patch('ui_preferences.base_dir',return_value=self.root);self.patch.start();self.addCleanup(self.patch.stop)
        self.rows=[];self.calls=[];self.native_fail=False
        self.bridge.call=self.fake
    def current(self):return {'status':'ready','calendar_id':'fake-managed','account':'local','reminders':copy.deepcopy(self.rows)}
    def fake(self,mode,payload=None,**kwargs):
        self.calls.append((mode,copy.deepcopy(payload)))
        if mode=='apply':
            if self.native_fail:return {'status':'commit_failed'}
            for wanted in payload['tasks']:
                n=next((n for n in self.rows if n['key']==wanted['key']),None)
                if wanted.get('alarms_only'):
                    if n:n['alarms']=[]
                    continue
                if n is None:
                    n={'key':wanted['key'],'id':'native-'+wanted['key'],'title':wanted['title'],'notes':wanted['notes'], 'priority':9,'labels':['personal'],'progress':{'steps':[True,False]}}
                    self.rows.append(n)
                elif not wanted.get('preserve_content'):
                    n.update(title=wanted['title'],notes=wanted['notes'])
                n.update(completed=wanted['completed'],due_epoch=wanted['due_epoch'],alarms=wanted['alarm_epochs'])
        return self.current()
    def plan(self):return self.bridge.plan(self.current())
    def apply(self,plan=None):
        plan=plan or self.plan();return self.bridge.apply(plan['digest'],authorize_write=True)
    def create(self):
        result=self.apply();self.assertEqual(result['status'],'ready');self.calls=[]
    def mutate_state(self,key,**patches):
        states=self.store.task_states();states[key].update(patches);self.store.save_state(key,states[key])
    def write_index(self): (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(self.index))
    def save(self,**patches):
        values=copy.deepcopy(policy.DEFAULTS);values.update(patches)
        return preferences.save({'values':values,'revision':preferences.snapshot()['revision']})
    def full_keys(self,plan):return sorted(p['key'] for p in plan['payloads'] if not p.get('alarms_only'))
    def test_parity_all_controls_and_deterministic_digest(self):
        for values in ({},{'excluded_course_ids':['43','99']},{'types':['manual']},{'categories':[]},{'exclude_submitted':False,'exclude_local_done':False}):
            self.save(**values);plan=self.plan();preview=local.inventory(self.root,preferences.snapshot()['values'],now=time.time())
            self.assertEqual(plan['selected_keys'],sorted(i['key'] for i in preview['items'] if i['included']))
            self.assertEqual(self.full_keys(plan),plan['selected_keys']);self.assertEqual(plan['digest'],self.plan()['digest'])
            self.assertFalse(plan['external_writes']);self.assertEqual(plan['counts']['delete'],0)
        self.assertEqual(self.calls,[])
    def test_saved_policy_reload_changes_plan(self):
        first=self.plan();self.save(excluded_course_ids=['42']);second=self.plan()
        self.assertNotEqual(first['digest'],second['digest']);self.assertNotIn('course_42/assignments/2',self.full_keys(second))
        fresh=Bridge(self.store,'unused');self.assertEqual(fresh.plan(self.current())['digest'],second['digest'])
    def test_excluded_courses_types_disabled_never_reach_fake_writer(self):
        self.save(excluded_course_ids=['43'],types=['canvas']);self.mutate_state('course_42/assignments/2',native_enabled=False)
        self.apply();self.assertFalse(any(m=='apply' for m,_ in self.calls));self.assertEqual(self.rows,[])
    def test_unknown_degraded_stale_never_full_writer_input(self):
        self.save(exclude_submitted=False,exclude_local_done=False)
        for status in ('UNKNOWN','DEGRADED','STALE'):
            fixture(self.root,self.now)
            if status=='UNKNOWN':(self.root/'RUN_RESULT.json').write_text('{}')
            elif status=='DEGRADED':
                for name in ('SOURCE_GENERATION','RUN_RESULT'):
                    p=self.root/(name+'.json');d=json.loads(p.read_text());d['status']='partial_failure';p.write_text(json.dumps(d))
                self.index['source_generation']['status']='partial_failure';self.write_index()
            else:
                self.now=time.time()-7*3600;fixture(self.root,self.now)
            plan=self.plan();self.assertFalse(any(k.startswith('course_') for k in self.full_keys(plan)))
    def test_manual_complete_and_canvas_submitted_are_distinct(self):
        self.index['items'][0]['submission']['workflow_state']='submitted';self.write_index()
        self.mutate_state('course_43/assignments/2',status='done');plan=self.plan()
        a={i['key']:i for i in plan['items']};self.assertIn('submitted',a['course_42/assignments/2']['reasons'])
        self.assertNotIn('local_done',a['course_42/assignments/2']['reasons']);self.assertIn('local_done',a['course_43/assignments/2']['reasons'])
        self.assertNotIn('submitted',a['course_43/assignments/2']['reasons']);self.save(exclude_local_done=False)
        self.assertIn('course_43/assignments/2',self.full_keys(self.plan()))
    def test_ddl_deferred_cannot_be_activated_by_cached_flags(self):
        self.mutate_state('course_42/assignments/2',personal_due=None,personal_due_override=False,native_enabled=True)
        self.index['items'][0].update(deadline_authoritative=True,deadline_actionable=True,due_basis='effective_user_due');self.write_index()
        with patch('deadline_authority.at_read',side_effect=AssertionError('No probe')):plan=self.plan()
        self.assertNotIn('course_42/assignments/2',self.full_keys(plan));self.assertEqual(plan['effective_ddl'],'DEFERRED')
    def test_sync_plan_dry_run_no_native_or_local_writes(self):
        before=self.store.task_states();plan=self.bridge.sync();self.assertEqual(plan['status'],'native_snapshot_required')
        self.assertEqual(self.calls,[]);self.assertEqual(before,self.store.task_states())
        self.assertEqual(self.bridge.sync(install=True)['status'],'installation_requires_separate_acceptance')
    def test_apply_authorization_and_digest_required(self):
        plan=self.plan()
        for auth in (False,None,1,'true'):
            self.assertEqual(self.bridge.apply(plan['digest'],authorize_write=auth)['status'],'write_authorization_required')
        self.assertEqual(self.bridge.apply('forged',authorize_write=True)['status'],'reviewed_plan_required');self.assertEqual(self.calls,[])
        raw=Bridge(self.store,'unused')
        with patch('subprocess.run',side_effect=AssertionError('No helper')):
            self.assertEqual(raw.call('apply',{'tasks':[]})['status'],'write_authorization_required')
            self.assertEqual(raw.call('install')['status'],'installation_requires_separate_acceptance')
    def test_unreviewed_preview_status_cannot_apply(self):
        wb=Workbench.__new__(Workbench);wb.root=self.root;wb.token='nonce';wb.bridge=self.bridge
        wb.reminders_preview();self.assertEqual(self.bridge.apply('missing',authorize_write=True)['status'],'reviewed_plan_required')
        self.assertEqual(self.calls,[])
    def test_policy_drift_blocks_before_writer(self):
        plan=self.plan();self.save(excluded_course_ids=['42']);self.assertEqual(self.apply(plan)['status'],'plan_changed')
        self.assertFalse(any(m=='apply' for m,_ in self.calls))
    def test_source_state_and_native_drift_block_before_writer(self):
        for kind in ('source','state','native'):
            fixture(self.root,self.now);self.rows=[];self.calls=[];plan=self.plan()
            if kind=='source':(self.root/'RUN_RESULT.json').write_text('{}')
            elif kind=='state':self.mutate_state('manual/test',status='done')
            else:self.rows=[dict(key='manual/other',id='changed',completed=False,alarms=[])]
            self.assertEqual(self.apply(plan)['status'],'plan_changed');self.assertFalse(any(m=='apply' for m,_ in self.calls))
    def test_plan_expiry_and_no_replay(self):
        plan=self.plan()
        with patch('native_reminders.time.time',return_value=plan['expires_at']+1):self.assertEqual(self.apply(plan)['status'],'plan_expired')
        self.assertEqual(self.calls,[]);self.create()
        self.assertEqual(self.apply(plan)['status'],'reviewed_plan_required')
    def test_read_failure_never_imports_missing_or_writes(self):
        plan=self.plan();before=self.store.task_states();self.bridge.call=lambda *a,**k:{'status':'read_timeout'}
        self.assertEqual(self.apply(plan)['status'],'plan_changed');self.assertEqual(before,self.store.task_states())
    def test_writer_failure_preserves_entire_local_state_and_policy(self):
        plan=self.plan();before=self.store.task_states();prefs=preferences.snapshot();self.native_fail=True
        self.assertEqual(self.apply(plan)['status'],'commit_failed');self.assertEqual(before,self.store.task_states());self.assertEqual(prefs,preferences.snapshot())
    def test_readback_failure_never_acknowledges_pending_edits(self):
        plan=self.plan();before=self.store.task_states();original=self.fake
        def corrupt(mode,payload=None,**kwargs):
            result=original(mode,payload,**kwargs)
            if mode=='apply':result['reminders'][0]['completed']=True
            return result
        self.bridge.call=corrupt;self.assertEqual(self.apply(plan)['status'],'alarm_verification_failed');self.assertEqual(before,self.store.task_states())
    def test_native_manual_content_priority_progress_preserved_on_update(self):
        self.create();n=self.rows[0];n.update(title='My label',notes='Unmarked personal notes\n\n个人备注：tail',priority=7,labels=['mine'],progress={'steps':[True]})
        preserved={k:copy.deepcopy(n[k]) for k in ('title','notes','priority','labels','progress')}
        self.mutate_state(n['key'],snooze_until=time.time()+900,pending_native=True)
        self.apply();self.assertEqual(preserved,{k:n[k] for k in preserved})
        wanted=next(p for m,body in self.calls if m=='apply' for p in body['tasks'] if p['key']==n['key']);self.assertTrue(wanted['preserve_content'])
    def test_native_completion_due_import_is_explicit_and_requires_replan(self):
        self.create();n=self.rows[0];n.update(completed=True,due_epoch=self.now+9999)
        before=self.store.task_states();plan=self.plan();self.assertEqual(before,self.store.task_states())
        result=self.apply(plan);self.assertEqual(result['status'],'native_observed_replan_required')
        state=self.store.task_states()[n['key']];self.assertEqual(state['status'],'done');self.assertEqual(state['personal_due'],n['due_epoch'])
        self.assertFalse(any(m=='apply' for m,_ in self.calls));self.assertNotIn(n['key'],self.full_keys(self.plan()))
    def test_pending_local_completion_is_separate_and_not_overwritten_by_native(self):
        self.create();self.save(exclude_local_done=False);key='course_42/assignments/2';self.mutate_state(key,status='done',pending_native=True)
        self.apply();self.assertTrue(next(n for n in self.rows if n['key']==key)['completed'])
        self.assertEqual(self.index['items'][0]['submission']['workflow_state'],'unsubmitted')
    def test_missing_native_not_recreated(self):
        self.create();self.rows=[];plan=self.plan();result=self.apply(plan)
        self.assertEqual(result['status'],'native_observed_replan_required');self.assertFalse(any(m=='apply' for m,_ in self.calls))
        self.assertEqual(self.full_keys(self.plan()),[])
    def test_stale_existing_source_only_pauses_alarms_preserves_pending_edits(self):
        self.save(types=['canvas']);self.create();key='course_42/assignments/2'
        self.mutate_state(key,status='doing',pending_native=True);old=copy.deepcopy(self.rows)
        with patch('native_reminders.time.time',return_value=self.now+7*3600):
            plan=self.plan();self.assertTrue(all(p.get('alarms_only') for p in plan['payloads']))
            self.assertEqual(self.apply(plan)['status'],'ready')
        self.assertEqual(self.rows[0],dict(old[0],alarms=[]));state=self.store.task_states()[key]
        self.assertTrue(state['pending_native']);self.assertEqual(state['status'],'doing')
    def test_missing_inventory_safety_only_not_deletion(self):
        self.create();(self.root/'assistant_shared/STUDY_INDEX.json').write_text('[]');plan=self.plan()
        self.assertEqual(plan['selected_keys'],[]);self.assertEqual(plan['counts']['delete'],0)
        self.assertTrue(all(p.get('alarms_only') for p in plan['payloads']));self.apply(plan)
        self.assertEqual(len(self.rows),3)
    def test_excluded_existing_courses_never_even_pause_writer_input(self):
        self.create();self.save(excluded_course_ids=['42','43']);self.index['items']=[];self.write_index();plan=self.plan()
        self.assertFalse(any(p['key'].startswith('course_') for p in plan['payloads']))
    def test_missing_inventory_type_exclusion_never_writer_input(self):
        self.create();self.save(types=['manual']);(self.root/'assistant_shared/STUDY_INDEX.json').write_text('[]')
        self.assertEqual(self.plan()['payloads'],[])

    def test_duplicate_invalid_native_and_unknown_policy_fail_closed(self):
        bad=dict(key='manual/x',id='fake',completed=False,alarms=[]);self.rows=[bad,bad];plan=self.plan()
        self.assertEqual(plan['status'],'plan_unavailable');self.assertEqual(plan['payloads'],[])
        self.rows=[];(self.root/'reminder_policy.json').write_text('{}');plan=self.plan()
        self.assertEqual(plan['selected_keys'],[]);self.assertEqual(plan['payloads'],[])
    def test_sqlite_failure_rolls_back_entire_import_transaction(self):
        self.create();self.rows[0]['completed']=True;self.rows[1]['completed']=True
        with self.store.db() as db:db.execute("CREATE TRIGGER fail_import BEFORE INSERT ON task_state WHEN NEW.key='course_43/assignments/2' BEGIN SELECT RAISE(ABORT,'test'); END")
        before=self.store.task_states();result=self.apply();self.assertEqual(result['status'],'local_commit_failed');self.assertEqual(before,self.store.task_states())
    def test_invalid_native_baseline_state_plan_unavailable(self):
        for field,value in (('native_due','malformed'),('native_due',True),('native_completed',1),('native_id',[])):
            fixture(self.root,self.now);self.mutate_state('course_42/assignments/2',**{field:value})
            plan=self.plan();self.assertEqual(plan['status'],'plan_unavailable');self.assertEqual(plan['payloads'],[])
    def test_wrong_readback_scope_never_acknowledges_state(self):
        plan=self.plan();before=self.store.task_states();original=self.fake
        def wrong(mode,payload=None,**kwargs):
            result=original(mode,payload,**kwargs)
            if mode=='apply':result['calendar_id']='wrong-calendar'
            return result
        self.bridge.call=wrong;self.assertEqual(self.apply(plan)['status'],'invalid_native_readback_scope')
        self.assertEqual(before,self.store.task_states())
    def test_receipt_matches_digest_and_writer_payload(self):
        plan=self.plan();self.apply(plan)
        body=next(body for mode,body in self.calls if mode=='apply')
        import hashlib
        self.assertEqual(hashlib.sha256(body['plan_json'].encode()).hexdigest(),body['plan_digest'])
        self.assertEqual(json.loads(body['plan_json'])['payloads'],body['tasks'])

    def test_helper_guard_and_manual_ownership_wiring_static(self):
        source=(Path(__file__).resolve().parents[1]/'macos/main.swift').read_text()
        self.assertIn('input["write_authorized"] as? Bool == true',source);self.assertIn('input["plan_version"] as? Int == 1',source)
        self.assertIn('if !preserveContent { reminder.title = title }',source);self.assertIn('if !preserveContent, let note',source)
        server=(Path(__file__).resolve().parents[1]/'src/workbench_server.py').read_text()
        self.assertNotIn("self.bridge.sync(install=True)",server);self.assertNotIn("self.bridge.call('authorize')",server)

if __name__=='__main__':unittest.main()
