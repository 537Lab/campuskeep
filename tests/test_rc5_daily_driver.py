"""Focused RC5 invariants: local batch recovery, source changes, consent and files."""
import json,sys,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from daily_driver import DailyDriver,changes
from workbench_store import Store as PersonalStore
from sync import Store as SourceStore
from c1_live import DesktopReadClient

class Desktop:
    config={'canvas_url':'https://canvas.example.invalid'}
    def __init__(self):self.calls=[];self.value={'course_scope':[1,2],'status':'idle'}
    def state(self):return self.value
    def save(self,value):self.value=value
    def start(self,body):self.calls.append(body);return {'ok':True}
class Idle:
    def state(self):return {'status':'idle'}
class RC5(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.wb=type('WB',(),{})();self.wb.root=self.root;self.wb.lock=threading.RLock();self.wb.store=PersonalStore(self.root)
        self.desktop=Desktop();self.daily=DailyDriver(self.wb,self.desktop,Idle(),Idle())
    def test_batch_is_recoverable_and_preserves_notes_and_original_state(self):
        a=self.wb.store.add_task({'title':'A','note':'Keep me'});b=self.wb.store.add_task({'title':'B'})
        before=self.wb.store.task_states()
        result=self.daily.bulk({'keys':[a,b],'status':'archived'})
        self.assertTrue(all(t['status']=='archived' for t in self.wb.store.tasks()))
        self.assertEqual(self.wb.store.task_states()[a]['note'],'Keep me')
        self.daily.undo({'id':result['undo_id']});self.assertEqual(self.wb.store.task_states(),before)
    def test_undo_rejects_later_edits_without_partial_restore(self):
        a=self.wb.store.add_task({'title':'A'});b=self.wb.store.add_task({'title':'B'})
        r=self.daily.bulk({'keys':[a,b],'status':'done'});self.wb.store.edit_task(b,{'note':'later edit'})
        with self.assertRaisesRegex(ValueError,'undo_conflict'):self.daily.undo({'id':r['undo_id']})
        self.assertTrue(all(t['status']=='done' for t in self.wb.store.tasks()))
    def test_no_startup_network_without_persistent_explicit_course_consent(self):
        self.daily.tick(True);self.assertEqual(self.desktop.calls,[])
        for value in ({'mode':'periodic','courses':[1],'interval':120},{'mode':'periodic','courses':[3],'interval':120,'consent':True}):
            with self.assertRaises(ValueError):self.daily.configure(value)
        self.daily.configure({'mode':'periodic','courses':[1,2],'interval':120,'consent':True})
        self.daily.tick(True);self.daily.tick(False)
        self.assertEqual(len(self.desktop.calls),1);self.assertEqual(self.desktop.calls[0]['courses'],[1,2])
        self.daily.configure({'mode':'manual','courses':[],'interval':120});self.daily.tick(True);self.assertEqual(len(self.desktop.calls),1)
    def test_auth_failure_pauses_schedule_and_unknown_date_never_reminds(self):
        self.daily.configure({'mode':'periodic','courses':[1],'interval':30,'consent':True})
        self.desktop.value['automatic_stop']='credentials';self.daily.tick(True)
        self.assertEqual(self.desktop.calls,[]);self.assertTrue(self.daily.preferences()['paused_reason'])
        self.daily.configure({'mode':'periodic','courses':[1],'interval':30,'consent':True})
        self.daily.tick(True);self.assertEqual(len(self.desktop.calls),1)
        view=self.daily.project({'tasks':[{'key':'course_1/assignments/3','kind':'canvas','status':'todo','due_epoch':time.time()+1000,'source_due':time.time()-1000}]})
        self.assertEqual(view['tasks'][0]['status'],'waiting');self.assertIsNone(view['tasks'][0]['reminder_at'])
    def test_completion_archive_and_target_change_update_reminder(self):
        key=self.wb.store.add_task({'title':'A','due_at':time.time()+5*86400})
        with self.assertRaisesRegex(ValueError,'custom_reminder_required'):self.wb.store.edit_task(key,{'reminder_offset':'custom','reminder_custom':None})
        self.wb.store.edit_task(key,{'reminder_offset':'1'})
        first=self.daily.project({'tasks':self.wb.store.tasks()})['tasks'][0]['reminder_at'];self.assertIsNotNone(first)
        self.wb.store.edit_task(key,{'personal_due':time.time()+10*86400})
        self.assertGreater(self.daily.project({'tasks':self.wb.store.tasks()})['tasks'][0]['reminder_at'],first)
        for status in ('done','archived','waiting'):
            self.wb.store.edit_task(key,{'status':status});self.assertIsNone(self.daily.project({'tasks':self.wb.store.tasks()})['tasks'][0]['reminder_at'])
    def test_elapsed_reminders_stay_actionable_until_disabled(self):
        now=time.time()
        key=self.wb.store.add_task({'title':'Elapsed','due_at':now-10*86400})
        self.wb.store.edit_task(key,{'reminder_offset':'1'})
        t=self.daily.project({'tasks':self.wb.store.tasks()})['tasks'][0]
        self.assertEqual(t['reminder_state'],'elapsed');self.assertTrue(t['reminder_due'])
        self.wb.store.edit_task(key,{'personal_due':now+10*86400})
        t=self.daily.project({'tasks':self.wb.store.tasks()})['tasks'][0]
        self.assertEqual(t['reminder_state'],'scheduled');self.assertFalse(t['reminder_due'])
        self.wb.store.edit_task(key,{'reminder_offset':'off'})
        t=self.daily.project({'tasks':self.wb.store.tasks()})['tasks'][0]
        self.assertEqual(t['reminder_state'],'off');self.assertIsNone(t['reminder_at'])

    def test_history_baseline_then_new_assignment_and_date_body_changes(self):
        source=SourceStore(self.root)
        a={'id':1,'name':'Task','description':'first','due_at':'2026-10-24T00:00:00Z'}
        n={'id':2,'title':'Notice','message':'first'}
        for family,rows in [('assignments',[a]),('announcements',[n])]:source.ingest('course_1',family,rows,'one',observed_at='2026-10-20T00:00:00Z')
        self.assertEqual(changes(self.root,set()),[])
        source.ingest('course_1','assignments',[dict(a,description='second',due_at='2026-10-25T00:00:00Z'),dict(a,id=3)],'two',observed_at='2026-10-21T00:00:00Z')
        source.ingest('course_1','announcements',[dict(n,message='second')],'two',observed_at='2026-10-21T00:00:00Z')
        rows=changes(self.root,set());self.assertEqual(len(rows),3)
        self.assertTrue(any('截止日期变化' in r['labels'] and '作业要求修改' in r['labels'] for r in rows))
        self.assertTrue(all(r['read'] for r in changes(self.root,{r['id'] for r in rows})));source.db.close()
    def test_transient_link_parameters_do_not_become_content_updates(self):
        from desktop_sync import DesktopSync
        desktop=DesktopSync.__new__(DesktopSync);desktop.wb=self.wb;desktop.config={'canvas_url':'https://canvas.example.invalid'}
        description='<a href="https://canvas.example.invalid/courses/1/files/3/download?verifier=ONE">Read</a>'
        batch={'course':{'id':1,'name':'Synthetic','course_code':'TEST'},'assignments':[{'id':1,'name':'Task','description':description}],'announcements':[]}
        desktop.apply_batches([batch],'one','mock',complete=True)
        batch['assignments'][0]['description']=description.replace('ONE','TWO')
        result=desktop.apply_batches([batch],'two','mock',complete=True)
        self.assertEqual(result[1]['change_summary'],'没有新变化');self.assertEqual(changes(self.root,set()),[])
    def test_title_only_changes_do_not_claim_requirement_or_body_edits(self):
        source=SourceStore(self.root)
        for kind,title_field,body_field in [('assignments','name','description'),('announcements','title','message')]:
            original={'id':1,title_field:'Original',body_field:'Same body'}
            source.ingest('course_1',kind,[original],'one',observed_at='2026-10-20T00:00:00Z')
            source.ingest('course_1',kind,[dict(original,**{title_field:'Renamed'})],'two',observed_at='2026-10-21T00:00:00Z')
        labels=[label for row in changes(self.root,set()) for label in row['labels']]
        self.assertEqual(set(labels),{'作业标题修改','公告标题修改'});source.db.close()
    def test_successful_sync_distinguishes_baseline_unchanged_and_changed(self):
        from desktop_sync import DesktopSync
        desktop=DesktopSync.__new__(DesktopSync);desktop.wb=self.wb;desktop.config={'canvas_url':'https://canvas.example.invalid'}
        batch={'course':{'id':1,'name':'Synthetic','course_code':'TEST'},'assignments':[{'id':1,'name':'Task','description':'original'}],'announcements':[]}
        first=desktop.apply_batches([batch],'one','mock',complete=True)
        self.assertEqual(first[1]['change_summary'],'历史基线已导入')
        second=desktop.apply_batches([batch],'two','mock',complete=True)
        self.assertEqual(second[1]['change_summary'],'没有新变化')
        batch['assignments'][0]['description']='updated'
        third=desktop.apply_batches([batch],'three','mock',complete=True)
        self.assertEqual(third[1]['change_count'],1)
    def test_incomplete_history_cannot_prove_new_items(self):
        source=SourceStore(self.root)
        source.ingest('course_1','assignments',[{'id':1,'name':'Partial'}],'partial',complete=False,observed_at='2026-10-19T00:00:00Z')
        source.ingest('course_1','assignments',[{'id':1,'name':'Partial'},{'id':2,'name':'Existing unknown'}],'baseline',complete=True,observed_at='2026-10-20T00:00:00Z')
        self.assertEqual(changes(self.root,set()),[])
        source.ingest('course_1','assignments',[{'id':1,'name':'Partial'},{'id':2,'name':'Existing unknown'},{'id':3,'name':'Genuinely new observation'}],'next',complete=True,observed_at='2026-10-21T00:00:00Z')
        self.assertEqual(len(changes(self.root,set())),1);source.db.close()
    def test_complete_empty_import_then_first_item_is_new(self):
        source=SourceStore(self.root)
        source.ingest('course_1','assignments',[],'one',observed_at='2026-10-20T00:00:00Z')
        source.ingest('course_1','assignments',[{'id':1,'name':'New','description':'a'}],'two',observed_at='2026-10-21T00:00:00Z')
        self.assertEqual(changes(self.root,set())[0]['labels'],['新作业']);source.db.close()
    def test_opaque_cursor_pagination_and_full_file_catalog_over_ten_pages(self):
        client=DesktopReadClient('https://canvas.example.invalid',budget=140,max_pages=50)
        def get(path):
            index=len(client.receipts)+1;client.receipts.append(path)
            return {'data':[{'id':index}], 'wire':{'observed_at':'2026-10-23T00:00:00Z'},'link':f'<https://canvas.example.invalid/api/v1/courses/1/files?per_page=37&bookmark=opaque{index}>; rel="next"' if index<12 else ''}
        client.get=get
        self.assertEqual(len(client.list('/api/v1/courses/1/files?per_page=100')),12)
        self.assertIn('bookmark=opaque',client.receipts[-1])
        client.close()

if __name__=='__main__':unittest.main()
