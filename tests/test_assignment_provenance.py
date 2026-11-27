"""Offline request/row integrity contracts; never effective DDL authority."""
import copy
import datetime as dt
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sync
import study_portal
import assignment_provenance as proof
import test_deadline_applicability as baseline

class Response(io.BytesIO):
    def __init__(self, value, link=''):
        super().__init__(json.dumps(value).encode()); self.headers={'Link':link};self.url=None
    def geturl(self):return self.url

class AssignmentProvenance(unittest.TestCase):
    def setUp(self):
        # Receipts bind to the configured Canvas origin. Pin a synthetic origin
        # here so the suite proves that contract without reading the machine's
        # installed config or depending on which Canvas instance it names.
        self.config_dir=tempfile.TemporaryDirectory()
        config=Path(self.config_dir.name)/'config.json'
        config.write_text(json.dumps({'canvas_url':'https://canvas.example',
                                      'data_root':str(Path(self.config_dir.name)/'data')}))
        previous_config=os.environ.get('CAMPUSKEEP_CONFIG')
        os.environ['CAMPUSKEEP_CONFIG']=str(config)
        def restore_config():
            if previous_config is None:os.environ.pop('CAMPUSKEEP_CONFIG',None)
            else:os.environ['CAMPUSKEEP_CONFIG']=previous_config
        self.addCleanup(restore_config); self.addCleanup(self.config_dir.cleanup)
        self.h=baseline.DeadlineApplicability(); self.h.setUp(); self.addCleanup(self.h.tearDown)
        self.h.source.ingest('account','profile',{'id':901},self.h.run)
        self.h.source.endpoint('account','profile','ok',self.h.run)
        self.api=sync.API.__new__(sync.API);self.api.base='https://canvas.example'; self.api.check_budget=lambda:None
        self.job=sync.Sync({},self.api,self.h.source);self.job.stamp=self.h.run;self.job.user_id=901
        self.params={'include[]':['submission','assignment_visibility','overrides'],'override_assignment_dates':'true'}
        self.job.profile_request_context=(self.api,proof.page_metadata('https://canvas.example/api/v1/users/self/profile?per_page=100'),self.h.run)
    def fetch(self,body=None,params=None,kind='assignments',path='courses/42/assignments',responses=None):
        body=[copy.deepcopy(self.h.assignment)] if body is None else body
        replies=list(responses or [Response(body)])
        def request(url):
            value=replies.pop(0)
            if isinstance(value,Exception):raise value
            if value.url is None:value.url=url
            return value
        with patch.object(self.api,'request',side_effect=request),patch.object(sync,'now',return_value=self.h.run),patch.object(sync,'ensure_awake'),patch.object(self.job,'progress'),patch.object(self.job,'discover_referenced_files'):
            self.job.fetch('course_42',kind,path,self.params if params is None else params)
        return self.build()
    def build(self):
        index=study_portal.build(self.h.root)
        item=next(i for i in index['items'] if i['kind']=='assignments')
        return index,item,self.h.store.tasks()[0]
    def receipt(self):
        return self.h.source.db.execute('SELECT body,hash FROM assignment_receipts WHERE kind="assignments"').fetchone()
    def assert_unknown(self,row):
        self.assertEqual(row['deadline_applicability'],'UNKNOWN');self.assertFalse(row['deadline_authoritative']);self.assertEqual(row['bucket'],'review')
    def test_actual_request_receipt_and_row_join(self):
        _,item,row=self.fetch()
        p=row['assignment_provenance'];r=json.loads(self.receipt()[0])
        self.assertEqual(p['status'],'VERIFIED');self.assertEqual(item['assignment_provenance'],p)
        self.assertNotIn('requester',p);self.assertNotIn('profile_id',p)
        self.assertNotIn('901',list(p.values()));self.assertNotIn(901,list(p.values()))
        self.assertEqual(r['params']['override_assignment_dates'],'true');self.assertEqual(r['params']['per_page'],100)
        self.assertEqual(r['params']['include[]'],sorted(self.params['include[]']))
        self.assertEqual(r['requester']['profile_id'],'901');self.assertEqual(r['source_run_id'],self.h.run)
        self.assert_unknown(row)
    def test_receipt_determinism(self):
        self.fetch();first=self.receipt()
        self.fetch(params=dict(reversed(list(self.params.items()))));self.assertEqual(self.receipt(),first)
        self.assertEqual(proof.sha(json.loads(first[0])),first[1])
    def test_receipt_allowlist_secret_safety(self):
        params=dict(self.params,access_token='synthetic-secret',Authorization='Bearer synthetic-secret',cookie='synthetic-secret',other='synthetic-secret')
        _,_,row=self.fetch(params=params)
        text=self.receipt()[0]
        for bad in ('synthetic-secret','Authorization','cookie','access_token'):self.assertNotIn(bad,text)
        self.assertEqual(row['assignment_provenance']['status'],'DEGRADED');self.assert_unknown(row)
    def test_origin_and_principal_reject_secrets(self):
        for value in ('https://user:synthetic-secret@canvas.example','https://canvas.example?token=synthetic-secret','https://canvas.example/path/synthetic-secret'):
            self.assertIsNone(proof.origin(value));self.assertIsNone(proof.page_metadata(value+'/api/v1/courses/42/assignments'))
        for value in (True,'synthetic-secret','901@example.com'):
            self.assertIsNone(proof.numeric_id(value))
    def test_false_mode_is_binding_only(self):
        _,_,row=self.fetch(params=dict(self.params,override_assignment_dates='false'))
        self.assertEqual(row['assignment_provenance']['status'],'VERIFIED')
        self.assertEqual(row['assignment_provenance']['request_mode'],'explicit_false');self.assert_unknown(row)
    def test_default_mode_recorded_not_retroactively_inferred(self):
        _,_,row=self.fetch(params={'include[]':['submission']})
        self.assertEqual(row['assignment_provenance']['request_mode'],'documented_default');self.assert_unknown(row)
    def test_malformed_mode_is_degraded(self):
        _,_,row=self.fetch(params=dict(self.params,override_assignment_dates='synthetic-secret'))
        self.assertNotIn('synthetic-secret',self.receipt()[0]);self.assertEqual(row['assignment_provenance']['status'],'DEGRADED')
    def test_missing_null_and_invalid_survive_index_and_tasks(self):
        for value,state in [('MISSING','MISSING'),(None,'PRESENT_NULL'),('bad','INVALID'),('2035-11-04T01:30:00-04:00','PRESENT_VALID_TZ')]:
            body=copy.deepcopy(self.h.assignment)
            if value=='MISSING':body.pop('due_at')
            else:body['due_at']=value
            _,item,row=self.fetch(body=[body])
            self.assertEqual(item['due_at_state'],state);self.assertEqual(row['due_at_state'],state)
            self.assertEqual(row['assignment_provenance']['due_at_state'],state);self.assert_unknown(row)
    def test_legacy_without_receipt_stays_unknown(self):
        _,item,row=self.build();self.assertEqual(row['assignment_provenance']['status'],'UNKNOWN');self.assert_unknown(row)
        self.h.source.db.execute('DROP TABLE assignment_bindings');self.h.source.db.execute('DROP TABLE assignment_receipts');self.h.source.db.commit()
        _,_,row=self.build();self.assertEqual(row['assignment_provenance']['status'],'DEGRADED');self.assert_unknown(row)
    def test_same_run_receipt_is_not_reused_for_legacy_ingest(self):
        self.fetch();self.h.source.ingest('course_42','assignments',[self.h.assignment],self.h.run)
        _,_,row=self.build();self.assertEqual(row['assignment_provenance']['status'],'UNKNOWN')
    def test_raw_missing_corrupt_and_symlink_fail_closed_at_read(self):
        _,_,row=self.fetch();h=row['assignment_provenance']['snapshot_hash'];path=self.h.root/'raw/course_42/assignments'/(h+'.json');original=path.read_bytes()
        for mode in ('missing','corrupt','symlink'):
            path.unlink(missing_ok=True)
            if mode=='corrupt':path.write_text('{}')
            elif mode=='symlink':
                target=self.h.root/'target';target.write_bytes(original);path.symlink_to(target)
            row=self.h.store.tasks()[0];self.assertEqual(row['assignment_provenance']['status'],'DEGRADED');self.assert_unknown(row)
            path.unlink(missing_ok=True);path.write_bytes(original)
    def test_mutated_object_and_observation_hash_fail_closed(self):
        self.fetch();body=dict(self.h.assignment,due_at='2035-01-01T00:00:00Z')
        self.h.source.db.execute('UPDATE objects SET body=? WHERE kind="assignments"',(proof.packed(body),));self.h.source.db.commit()
        self.assertEqual(self.h.store.tasks()[0]['assignment_provenance']['status'],'DEGRADED')
        self.fetch();self.h.source.db.execute('UPDATE observations SET snapshot_hash=? WHERE kind="assignments"',('0'*64,));self.h.source.db.commit()
        self.assertEqual(self.h.store.tasks()[0]['assignment_provenance']['status'],'DEGRADED')
    def test_index_tamper_cannot_keep_verified_binding(self):
        index,item,_=self.fetch();item['due_at']='2035-01-01T00:00:00Z'
        (self.h.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(index))
        row=self.h.store.tasks()[0];self.assertEqual(row['assignment_provenance']['status'],'DEGRADED');self.assert_unknown(row)
    def test_requester_swap_and_profile_failure_fail_closed(self):
        self.fetch();self.h.source.ingest('account','profile',{'id':902},self.h.run)
        row=self.h.store.tasks()[0];self.assertEqual(row['assignment_provenance']['status'],'DEGRADED');self.assert_unknown(row)
        self.h.source.ingest('account','profile',{'id':901},self.h.run);self.fetch()
        self.h.source.endpoint('account','profile','HTTP_403',self.h.run)
        self.assertEqual(self.h.store.tasks()[0]['assignment_provenance']['status'],'DEGRADED')
    def test_request_without_profile_remains_degraded(self):
        self.job.user_id=None;_,_,row=self.fetch()
        self.assertIsNone(json.loads(self.receipt()[0])['requester']);self.assertEqual(row['assignment_provenance']['status'],'DEGRADED')
    def test_duplicate_ids_and_wrong_course_fail_closed(self):
        _,_,row=self.fetch(body=[self.h.assignment,self.h.assignment]);self.assertEqual(row['assignment_provenance']['status'],'DEGRADED')
        _,_,row=self.fetch(body=[dict(self.h.assignment,course_id=99)]);self.assertEqual(row['assignment_provenance']['status'],'DEGRADED')
    def test_wrong_path_and_detail_cannot_certify_collection(self):
        _,_,row=self.fetch(path='courses/99/assignments');self.assertEqual(row['assignment_provenance']['status'],'UNKNOWN')
        self.fetch(body=self.h.assignment,kind='assignment_2',path='courses/42/assignments/2')
        self.assertEqual(self.h.store.tasks()[0]['assignment_provenance']['status'],'UNKNOWN')
    def test_later_page_failure_preserves_old_receipt_but_degrades_freshness(self):
        self.fetch();old=self.receipt()
        nexturl='https://canvas.example/api/v1/courses/42/assignments?cursor=opaque'
        _,_,row=self.fetch(responses=[Response([{'id':999}],'<'+nexturl+'>; rel="next"'),sync.Failure('HTTP_403')])
        self.assertEqual(self.receipt(),old);self.assertNotEqual(row['source_trust'],'CURRENT');self.assertEqual(row['assignment_provenance']['status'],'DEGRADED');self.assert_unknown(row)
    def test_changed_pagination_mode_is_degraded(self):
        nexturl='https://canvas.example/api/v1/courses/42/assignments?cursor=synthetic-secret&override_assignment_dates=false'
        _,_,row=self.fetch(responses=[Response([self.h.assignment],'<'+nexturl+'>; rel="next"'),Response([{'id':3,'due_at':None}])])
        self.assertNotIn('synthetic-secret',self.receipt()[0]);self.assertEqual(row['assignment_provenance']['status'],'DEGRADED')
    def test_receipt_and_binding_transaction_roll_back_together(self):
        self.fetch();tables=('objects','observations','observation_times','assignment_receipts','assignment_bindings')
        before={t:self.h.source.db.execute('SELECT * FROM '+t).fetchall() for t in tables}
        self.h.source.db.execute('CREATE TRIGGER reject_proof BEFORE INSERT ON observations BEGIN SELECT RAISE(ABORT, "test"); END')
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):self.fetch(body=[dict(self.h.assignment,due_at=None)])
        self.assertEqual({t:self.h.source.db.execute('SELECT * FROM '+t).fetchall() for t in tables},before)
    def test_fetch_many_receipt_uses_its_own_pages(self):
        def response(url):
            value=Response([self.h.assignment]);value.url=url;return value
        with patch.object(self.api,'request',side_effect=response),patch.object(sync,'now',return_value=self.h.run),patch.object(sync,'ensure_awake'),patch.object(self.job,'progress'),patch.object(self.job,'discover_referenced_files'):
            self.job.fetch_many([('course_42','assignments','courses/42/assignments',self.params)])
        _,_,row=self.build();self.assertEqual(row['assignment_provenance']['status'],'VERIFIED');self.assert_unknown(row)
    def test_redirected_assignment_and_profile_are_not_certified(self):
        response=Response([self.h.assignment]);response.url='https://other.example/private-token'
        _,_,row=self.fetch(responses=[response]);self.assertNotEqual(row['assignment_provenance']['status'],'VERIFIED')
        response=Response({'id':901});response.url='https://other.example/private-token'
        with patch.object(self.api,'request',return_value=response),patch.object(sync,'now',return_value=self.h.run),patch.object(sync,'ensure_awake'),patch.object(self.job,'progress'),patch.object(self.job,'discover_referenced_files'):
            self.job.fetch('account','profile','users/self/profile')
        _,_,row=self.fetch();self.assertEqual(row['assignment_provenance']['status'],'DEGRADED');self.assertIsNone(json.loads(self.receipt()[0])['requester'])
        self.assertNotIn('private-token',self.receipt()[0])
    def test_profile_transport_and_client_are_required(self):
        self.job.profile_request_context=None;_,_,row=self.fetch();self.assertEqual(row['assignment_provenance']['status'],'DEGRADED')
        self.job.profile_request_context=(object(),proof.page_metadata('https://canvas.example/api/v1/users/self/profile?per_page=100'),self.h.run)
        _,_,row=self.fetch();self.assertEqual(row['assignment_provenance']['status'],'DEGRADED')
    def test_source_expiry_and_partial_round_still_degrade(self):
        self.fetch()
        at=dt.datetime.fromisoformat(self.h.run).timestamp()+7*3600
        with patch('workbench_store.time.time',return_value=at):row=self.h.store.tasks()[0]
        self.assertEqual(row['source_trust'],'STALE');self.assertEqual(row['assignment_provenance']['status'],'DEGRADED');self.assert_unknown(row)
        gen=self.h.root/'SOURCE_GENERATION.json';data=json.loads(gen.read_text());data['status']='partial_failure';gen.write_text(json.dumps(data))
        _,_,row=self.build();self.assertNotEqual(row['source_trust'],'CURRENT');self.assert_unknown(row)

if __name__=='__main__':unittest.main()
