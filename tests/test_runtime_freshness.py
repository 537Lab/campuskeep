"""Consumer lifetime regression cases; entirely synthetic and offline."""
import copy
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import study_portal
from test_source_freshness import fixture
from workbench_store import Store
from native_reminders import Bridge
from reminder_export_test_support import authorize_fake_bridge
from source_runtime import read_object,completed_generation,confirmation_at_read

class RuntimeFreshness(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        fixture(self.root);self.index=study_portal.build(self.root)
        self.path=self.root/'assistant_shared/STUDY_INDEX.json'
        self.item=next(i for i in self.index['items'] if i['kind']=='assignments')
        self.item['submission']['workflow_state']='unsubmitted'
        self.write();self.store=Store(self.root)
        self.observation=dt.datetime.fromisoformat(self.item['last_seen'])
    def tearDown(self):self.temp.cleanup()
    def write(self):self.path.write_text(json.dumps(self.index))
    def task(self,age=0):
        with patch('workbench_store.time.time',return_value=(self.observation+dt.timedelta(hours=age)).timestamp()):
            return self.store.tasks()[0]
    def bridge(self,rows=None):
        bridge=Bridge(self.store,'unused');bridge.rows=copy.deepcopy(rows or []);bridge.applied=[]
        def call(mode,payload=None,**kwargs):
            if mode=='apply':
                bridge.applied.extend(copy.deepcopy(payload['tasks']))
                for desired in payload['tasks']:
                    old=next((n for n in bridge.rows if n['key']==desired['key']),None)
                    if desired.get('alarms_only'):
                        if old:old['alarms']=[]
                        continue
                    row=dict(key=desired['key'],id='synthetic-native',title=desired['title'],notes=desired['notes'],
                             completed=desired['completed'],due_epoch=desired['due_epoch'],alarms=desired['alarm_epochs'])
                    bridge.rows=[n for n in bridge.rows if n['key']!=row['key']]+[row]
            return {'status':'ready','calendar_id':'synthetic','account':'local','reminders':copy.deepcopy(bridge.rows)}
        bridge.call=call;authorize_fake_bridge(bridge);return bridge
    def test_fresh_and_exact_six_hour_boundary(self):
        self.assertEqual(self.task()['source_trust'],'CURRENT')
        self.assertEqual(self.task(6)['source_trust'],'CURRENT')
        row=self.task(6+1/3600);self.assertEqual(row['source_trust'],'STALE')
        self.assertFalse(row['actionable']);self.assertEqual(row['bucket'],'review')
        self.assertEqual(row['reminder_plan'],[])
    def test_age_does_not_use_regenerated_index_or_cached_age(self):
        self.index['generated_at']=dt.datetime.now(dt.timezone.utc).isoformat()
        self.item['source_confirmation']['age_hours']=0;self.write()
        self.assertEqual(self.task(7)['source_trust'],'STALE')
    def test_generation_disappears_or_changes_without_index_rebuild(self):
        for record in ({'status':'running'},{'status':'success','source_generation_id':'different'},[],{}):
            (self.root/'RUN_RESULT.json').write_text(json.dumps(record))
            row=self.task();self.assertEqual(row['source_trust'],'UNKNOWN');self.assertFalse(row['native_enabled'])
    def test_invalid_completed_status_is_not_completion(self):
        for outcome in (None,'failed','deferred','arbitrary',[],{}):
            (self.root/'RUN_RESULT.json').write_text(json.dumps({'source_generation_id':self.index['source_generation']['id'],'status':outcome}))
            self.assertFalse(completed_generation(self.root)['verified'])
    def test_cloud_failure_suffix_does_not_erase_canvas_success(self):
        run=read_object(self.root/'RUN_RESULT.json');run['status']='success; cloud_failure'
        (self.root/'RUN_RESULT.json').write_text(json.dumps(run))
        self.assertEqual(self.task()['source_trust'],'CURRENT')
    def test_partial_generation_and_endpoint_limit_are_degraded(self):
        for path in ('SOURCE_GENERATION.json','RUN_RESULT.json'):
            record=read_object(self.root/path);record['status']='partial_failure';(self.root/path).write_text(json.dumps(record))
        self.index['source_generation']['status']='partial_failure';self.write()
        self.assertEqual(self.task()['source_trust'],'DEGRADED')
        self.assertFalse(self.task()['actionable'])
    def test_missing_endpoint_coverage_is_unknown(self):
        self.index.pop('source_health');self.write();self.assertEqual(self.task()['source_trust'],'UNKNOWN')
    def test_bad_confirmation_fields_never_claim_current(self):
        original=copy.deepcopy(self.item['source_confirmation'])
        for field,value in (('endpoint','submission_2'),('endpoint',[]),('observation_at',None),('checked','2026-10-01T12:00:00'),('last_success',3),('confirmed_in_generation','true')):
            self.item['source_confirmation']=dict(original,**{field:value});self.write()
            self.assertEqual(self.task()['source_trust'],'UNKNOWN')
        for value in (None,[],3,'current'):
            self.item['source_confirmation']=value;self.write();self.assertEqual(self.task()['source_trust'],'UNKNOWN')
    def test_malformed_freshness_and_submission_remain_historical(self):
        self.item['freshness']=['bad'];self.item['submission']=[]
        self.item['due_at']=['bad'];self.write()
        row=self.task();self.assertIsNone(row['due_epoch'])
        self.assertEqual(row['canvas_submission_value'],'unknown')
        self.item['freshness']={'last_success':3};self.write()
        self.assertIsNone(self.task()['source_age_hours'])
    def test_future_and_mismatched_object_times(self):
        for value in ((dt.datetime.now(dt.timezone.utc)+dt.timedelta(hours=1)).isoformat(),(self.observation-dt.timedelta(minutes=1)).isoformat()):
            self.item['last_seen']=value;self.write();self.assertEqual(self.task()['source_trust'],'UNKNOWN')
    def test_submission_clock_is_independent(self):
        # Both endpoints belong to one completed generation, but submission is older.
        old=(self.observation-dt.timedelta(hours=7)).isoformat()
        self.item['submission_confirmation'].update({k:old for k in ('observation_at','item_last_seen','checked','last_success')})
        for row in self.index['source_health']:
            if row['endpoint']=='submission_2':row.update(checked=old,last_success=old)
        self.write();row=self.task();self.assertEqual(row['source_trust'],'CURRENT')
        self.assertEqual(row['submission_confirmation']['trust_status'],'STALE')
        self.assertFalse(row['actionable']);self.assertIn('本轮未确认',row['canvas_submission'])
        self.assertEqual(row['actionability_status'],'submission_needs_review')
        self.assertIn('submission_needs_review',self.store.export_tasks().read_text())
        bridge=self.bridge();bridge.sync();self.assertEqual(bridge.applied,[])
    def test_stale_manual_completion_and_personal_date_are_preserved(self):
        self.store.edit_task(self.item['key'],{'status':'done','personal_due':time.time()+3600,'native_enabled':True})
        row=self.task(7);self.assertEqual(row['status'],'done');self.assertEqual(row['completion_basis'],'local_manual')
        self.assertEqual(row['due_basis'],'personal_due_override');self.assertEqual(row['canvas_submission_value'],'unsubmitted')
        self.assertEqual(row['native_source_trust'],'STALE')
    def test_stale_existing_reminder_only_clears_alarms(self):
        old=dict(key=self.item['key'],id='kept',title='User title',notes='User notes',completed=True,due_epoch=time.time()+9999,alarms=[time.time()+3600])
        bridge=self.bridge([old])
        with patch('workbench_store.time.time',return_value=(self.observation+dt.timedelta(hours=7)).timestamp()):bridge.sync()
        self.assertEqual(bridge.applied,[dict(key=old['key'],alarms_only=True,allow_create=False,alarm_epochs=[],update_alarms=True)])
        self.assertEqual(bridge.rows,[dict(old,alarms=[])])
        self.assertEqual(self.store.setting('reminders_status')['source_gate'],'blocked')
    def test_pending_personal_edit_not_acknowledged_by_alarm_clear(self):
        self.store.edit_task(self.item['key'],{'status':'done'})
        bridge=self.bridge([dict(key=self.item['key'],id='kept',completed=False,due_epoch=time.time()+9999,alarms=[time.time()+3600])])
        with patch('workbench_store.time.time',return_value=(self.observation+dt.timedelta(hours=7)).timestamp()):bridge.sync()
        state=self.store.task_states()[self.item['key']]
        self.assertTrue(state['pending_native']);self.assertEqual(state['status'],'done')
    def test_generation_change_just_before_apply_blocks_creation(self):
        bridge=self.bridge();original=bridge.call
        def call(mode,payload=None,**kwargs):
            if mode=='list':(self.root/'RUN_RESULT.json').write_text(json.dumps({'status':'running'}))
            return original(mode,payload,**kwargs)
        bridge.call=call;bridge.sync();self.assertEqual(bridge.applied,[])
    def test_missing_index_clears_only_retained_source_alarms(self):
        key=self.store.add_task({'title':'Personal','due_at':(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=1)).isoformat()})
        source=dict(key=self.item['key'],id='kept',title='User title',notes='User notes',completed=True,due_epoch=time.time()+9999,alarms=[time.time()+3600])
        self.path.write_text('[]');bridge=self.bridge([source]);bridge.sync()
        self.assertEqual(next(n for n in bridge.rows if n['key']==source['key']),dict(source,alarms=[]))
        self.assertFalse(any(d['key']==key for d in bridge.applied))  # Shared unavailable preview blocks all full writes.
    def test_nonregular_and_malformed_metadata_fail_without_blocking(self):
        path=self.root/'RUN_RESULT.json'
        for kind in ('fifo','directory','symlink','hardlink','malformed'):
            path.unlink(missing_ok=True)
            if kind=='fifo':os.mkfifo(path)
            elif kind=='directory':path.mkdir()
            elif kind=='symlink':path.symlink_to(self.root/'SOURCE_GENERATION.json')
            elif kind=='hardlink':os.link(self.root/'SOURCE_GENERATION.json',path)
            else:path.write_text('{broken')
            start=time.monotonic();self.assertFalse(completed_generation(self.root)['verified'])
            self.assertLess(time.monotonic()-start,1)
            if path.is_dir():path.rmdir()
            else:path.unlink()
    def test_export_marks_source_stale_and_personal_progress_separately(self):
        self.store.edit_task(self.item['key'],{'status':'done'})
        with patch('workbench_store.time.time',return_value=(self.observation+dt.timedelta(hours=7)).timestamp()):text=self.store.export_tasks().read_text()
        self.assertIn('来源已过期',text);self.assertIn('local_manual',text);self.assertIn('本轮未确认',text)

if __name__=='__main__':unittest.main()
