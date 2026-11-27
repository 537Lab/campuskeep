"""Synthetic Tasks projection checks; configure before importing settings."""
import json,os,tempfile,unittest,sys,time,math
from pathlib import Path
from unittest.mock import patch
_fixture=tempfile.TemporaryDirectory(prefix='campuskeep-tasks-ddl-')
_config=Path(_fixture.name)/'config.json'
_config.write_text(json.dumps({'canvas_url':'https://canvas.invalid','timezone':'Asia/Hong_Kong','data_dir':_fixture.name,'courses':[]}))
_previous_config=os.environ.get('CAMPUSKEEP_CONFIG')
os.environ['CAMPUSKEEP_CONFIG']=str(_config)
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src')]
from workbench_store import Store,epoch
if _previous_config is None:os.environ.pop('CAMPUSKEEP_CONFIG',None)
else:os.environ['CAMPUSKEEP_CONFIG']=_previous_config
class TasksDDL(unittest.TestCase):
 def setUp(self):
  self.env=patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(_config)});self.env.start();self.addCleanup(self.env.stop)
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.store=Store(self.root)
 def tearDown(self):self.tmp.cleanup()
 def manual(self,key,due,course='DEMO2000',status='todo',category='optional'):
  self.store.save_state('manual/'+key,{'title':key,'course':course,'status':status,'due_epoch':due,'policy':{'category':category}})
 def test_time_orders_before_course_importance_with_stable_tie(self):
  now=time.time();self.manual('z',now+10,'Z',category='optional');self.manual('b',now+20,'A',category='graded');self.manual('a',now+20);self.manual('no',None);self.manual('done',now-10,status='done')
  self.assertEqual([x['key'] for x in self.store.tasks()],['manual/z','manual/a','manual/b','manual/no','manual/done'])
 def test_epoch_offsets_numeric_and_invalid(self):
  self.assertEqual(epoch('2030-01-01T08:00:00+08:00'),epoch('2030-01-01T00:00:00Z'))
  self.assertEqual(epoch(123),123)
  for value in (None,'not-date',float('nan'),float('inf'),10**30,253402300799,'2030-01-01T00:00:00',True):self.assertIsNone(epoch(value))
 def test_undated_overdue_and_done_buckets_separate(self):
  self.manual('old',time.time()-10);self.manual('no',None);self.manual('invalid',float('inf'));self.manual('done',None,status='done')
  rows={r['key']:r for r in self.store.tasks()}
  self.assertEqual(rows['manual/old']['bucket'],'overdue');self.assertEqual(rows['manual/no']['bucket'],'undated');self.assertEqual(rows['manual/invalid']['due_at'],None);self.assertEqual(rows['manual/done']['bucket'],'done')
 def assignment(self):
  (self.root/'assistant_shared').mkdir(exist_ok=True)
  item={'key':'course_1/assignments/2','title':'Source assignment','course':'DEMO1001','kind':'assignments','due_at':'2030-01-01T00:00:00Z','unlock_at':1893448800,'lock_at':'2030-01-02T00:00:00Z','submission':{'workflow_state':'unsubmitted'},'enrollments':[{'enrollment_state':'active'}]}
  (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps({'items':[item]}))
  return item
 def test_source_dates_distinct_and_untrusted_due_not_scheduled(self):
  item=self.assignment();row=self.store.tasks()[0]
  self.assertEqual(row['task_lane'],'review');self.assertEqual(row['source_unlock_at'],item['unlock_at']);self.assertEqual(row['source_lock_at'],epoch(item['lock_at']));self.assertEqual(row['source_due'],epoch(item['due_at']));self.assertFalse(row['deadline_authoritative']);self.assertEqual(row['reminder_plan'],[])
 def test_no_due_does_not_use_available_date(self):
  item=self.assignment();item['due_at']=None
  (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps({'items':[item]}))
  row=self.store.tasks()[0];self.assertIsNone(row['due_epoch']);self.assertIsNotNone(row['source_unlock_at'])
 def test_stale_source_personal_goal_and_completion_do_not_promote_canvas(self):
  item=self.assignment();target=time.time()+5000
  self.store.edit_task(item['key'],{'personal_due':target,'note':'my plan','status':'doing'})
  row=self.store.tasks()[0];self.assertEqual(row['due_epoch'],target);self.assertEqual(row['due_basis'],'personal_due_override');self.assertEqual(row['task_lane'],'review');self.assertFalse(row['actionable']);self.assertFalse(row['deadline_authoritative']);self.assertEqual(row['reminder_plan'],[])
  self.store.edit_task(item['key'],{'status':'done'});row=self.store.tasks()[0];self.assertEqual(row['completion_basis'],'local_manual');self.assertEqual(row['canvas_submission_value'],'unsubmitted')
  self.assertEqual(json.loads((self.root/'assistant_shared/STUDY_INDEX.json').read_text())['items'][0],item)
 def test_personal_time_rejects_nonfinite_and_boolean(self):
  self.manual('a',None)
  for value in (float('inf'),float('nan'),10**30,253402300799,True):
   with self.assertRaisesRegex(ValueError,'invalid_time'):self.store.edit_task('manual/a',{'personal_due':value})
 def test_existing_out_of_timezone_range_state_is_readable(self):
  self.manual('bad',253402300799);row=self.store.tasks()[0];self.assertIsNone(row['due_at']);self.assertEqual(row['bucket'],'undated')
 def test_clear_goal_retains_original_manual_goal(self):
  self.manual('a',time.time()+1000);self.store.edit_task('manual/a',{'personal_due':time.time()+2000});self.store.edit_task('manual/a',{'personal_due':None});self.assertEqual(self.store.tasks()[0]['due_basis'],'personal_task')
if __name__=='__main__':unittest.main()
