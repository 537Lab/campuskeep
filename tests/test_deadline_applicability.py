"""Synthetic evidence-retention and deadline uncertainty acceptance; no API calls."""
import copy
import datetime as dt
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import study_portal
from sync import Store as SourceStore
from workbench_store import Store
from test_source_freshness import fixture

class DeadlineApplicability(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.run=fixture(self.root);self.source=SourceStore(self.root)
        self.assignment=self.source.objects('course_42','assignments')[0]
        self.assignment['submission']={'workflow_state':'unsubmitted'}
        self.source.ingest('course_42','submission_2',{'id':92,'assignment_id':2,'workflow_state':'unsubmitted'},self.run)
        self.store=Store(self.root)
    def tearDown(self):
        self.source.db.close();self.temp.cleanup()
    def build(self):
        self.source.ingest('course_42','assignments',[self.assignment],self.run)
        index=study_portal.build(self.root)
        item=next(i for i in index['items'] if i['kind']=='assignments')
        return index,item,self.store.tasks()[0]
    def test_base_record_retained_but_not_effective_ddl(self):
        self.assignment.pop('overrides');self.assignment.pop('all_dates')
        _,item,row=self.build()
        self.assertEqual(item['due_at'],self.assignment['due_at'])
        self.assertEqual(row['source_trust'],'CURRENT')
        self.assertEqual(row['deadline_applicability'],'UNKNOWN')
        self.assertFalse(row['deadline_authoritative']);self.assertEqual(row['bucket'],'review')
        self.assertIsNotNone(row['source_due'])
    def test_personal_section_group_and_conflict_fields_survive_without_resolution(self):
        variants=[{'student_ids':[901]}, {'course_section_id':81}, {'group_id':61},
                  {'student_ids':[901],'course_section_id':81,'group_id':61}]
        for target in variants:
            with self.subTest(target=target):
                overrides=[dict(id=71,due_at='2035-11-04T01:30:00-04:00',**target),
                           dict(id=72,due_at=None,student_ids=[901])]
                dates=[{'base':True,'due_at':self.assignment['due_at']},
                       {'id':71,'due_at':overrides[0]['due_at']}]
                self.assignment.update(overrides=overrides,all_dates=dates,group_category_id=9)
                _,item,row=self.build()
                body=self.source.objects('course_42','assignments')[0]
                self.assertEqual(body['group_category_id'],9)
                self.assertEqual(body['overrides'],overrides)
                self.assertEqual(item['assessment']['overrides'],overrides)
                self.assertEqual(item['assessment']['all_dates'],dates)
                self.assertEqual(row['due_epoch'],dt.datetime.fromisoformat(self.assignment['due_at']).timestamp())
                self.assertEqual(row['deadline_applicability'],'UNKNOWN');self.assertEqual(row['bucket'],'review')
                raw=[json.loads(p.read_text()) for p in (self.root/'raw/course_42/assignments').glob('*.json')]
                self.assertTrue(any(x[0].get('overrides')==overrides for x in raw))
    def test_raw_identity_membership_presence_does_not_prove_precedence(self):
        observations=[('account','profile',{'id':901}),
                      ('account','enrollments',[{'id':1,'user_id':901,'course_id':42,'course_section_id':81,'enrollment_state':'active'}]),
                      ('course_42','enrollments',[{'id':1,'user_id':901,'course_id':42,'course_section_id':81,'enrollment_state':'active'}]),
                      ('account','groups',[{'id':61,'course_id':42,'group_category_id':9}]),
                      ('group_61','members',[{'id':901}]),
                      ('group_61','memberships',[{'id':11,'user_id':901,'group_id':61}])]
        for scope,kind,body in observations:
            self.source.ingest(scope,kind,body,self.run);self.source.endpoint(scope,kind,'ok',self.run)
        self.assignment.update(overrides=[{'id':71,'student_ids':[901],'due_at':'2035-04-01T00:00:00Z'},
                                           {'id':72,'course_section_id':81,'due_at':'2035-04-02T00:00:00Z'},
                                           {'id':73,'group_id':61,'due_at':'2035-04-03T00:00:00Z'}])
        _,_,row=self.build()
        self.assertEqual(row['source_trust'],'CURRENT');self.assertFalse(row['deadline_authoritative'])
        self.assertEqual(row['deadline_applicability'],'UNKNOWN')
    def test_missing_and_null_dates_do_not_invent_effective_due(self):
        for due in (None,[], 'invalid'):
            self.assignment['due_at']=due
            _,_,row=self.build();self.assertIsNone(row['due_epoch'])
            self.assertEqual(row['bucket'],'review');self.assertFalse(row['deadline_authoritative'])
    def test_cached_verified_label_cannot_promote_applicability(self):
        index,item,_=self.build()
        item.update(due_basis='effective_user_due',due_basis_label='Verified personal DDL',deadline_applicability='VERIFIED',deadline_authoritative=True)
        (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(index))
        row=self.store.tasks()[0]
        self.assertEqual(row['due_basis'],'canvas_due_at_unverified_for_user')
        self.assertEqual(row['deadline_applicability'],'UNKNOWN');self.assertFalse(row['deadline_authoritative'])
        self.assertNotIn('Verified',row['due_basis_label']);self.assertEqual(row['bucket'],'review')
    def test_personal_goal_is_separate_and_source_expiry_is_preserved(self):
        _,item,row=self.build();goal=dt.datetime.fromisoformat(self.run).timestamp()+3600
        self.store.edit_task(row['key'],{'personal_due':goal,'status':'doing'})
        with patch('workbench_store.time.time',return_value=goal-1800):row=self.store.tasks()[0]
        self.assertEqual(row['bucket'],'soon');self.assertEqual(row['due_basis'],'personal_due_override')
        self.assertFalse(row['deadline_authoritative']);self.assertEqual(row['deadline_applicability'],'UNKNOWN')
        self.assertNotEqual(row['source_due'],goal)
        with patch('workbench_store.time.time',return_value=goal+7*3600):row=self.store.tasks()[0]
        self.assertEqual(row['source_trust'],'STALE');self.assertEqual(row['bucket'],'review')
        self.assertEqual(row['personal_due'],goal);self.assertEqual(row['status'],'doing')
    def test_past_base_record_not_overdue_and_export_exposes_uncertainty(self):
        self.assignment['due_at']='2000-01-01T00:00:00Z'
        _,_,row=self.build();self.assertEqual(row['bucket'],'review')
        text=self.store.export_tasks().read_text()
        self.assertIn('Canvas 截止适用性: UNKNOWN',text)
        self.assertIn('有效个人 DDL 已确认: False',text)
        self.assertIn('2000-01-01',text)

if __name__=='__main__':unittest.main()
