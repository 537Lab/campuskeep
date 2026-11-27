"""Offline state-transition regressions; no Canvas, credentials or formal stores."""
import datetime as dt
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from sync import Store,Sync,Failure,due,mark_attempt
from sync_checkpoint import Checkpoint
from power_state import PowerGuard,Deferred
from workbench_store import Store as UserStore
from assignment_workflow import requirements
from news_timeline import source_times

class Incremental(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=Store(self.root);self.addCleanup(self.store.db.close)
        self.clock=dt.datetime(2035,1,2,10,tzinfo=dt.timezone.utc)
        self.a={'id':1,'name':'Lab','description':'Read the question.','due_at':'2035-02-01T10:00:00Z'}
        for target in ('socket.create_connection','subprocess.Popen','sync.credential','sync.API.request'):
            guard=patch(target,side_effect=AssertionError('external operation forbidden'));guard.start();self.addCleanup(guard.stop)
    def stamp(self,n):return (self.clock+dt.timedelta(minutes=n)).isoformat()
    def ingest(self,rows,n=0,**kwargs):self.store.ingest('course_1','assignments',rows,self.stamp(n),**kwargs)
    def count(self):return self.store.db.execute('select count(*) from changes').fetchone()[0]
    def test_import_replay_new_content_and_due_each_emit_once(self):
        self.ingest([self.a]);self.ingest([self.a],1);self.assertEqual(self.count(),1)
        b=dict(self.a,id=2);self.ingest([self.a,b],2);self.assertEqual(self.count(),2)
        a=dict(self.a,description='A source edit.');self.ingest([a,b],3)
        a=dict(a,due_at='2035-02-03T10:00:00Z');self.ingest([a,b],4);self.ingest([a,b],5)
        self.assertEqual(self.count(),4)
        row=self.store.db.execute('select before,after from changes where run=?',(self.stamp(4),)).fetchone()
        self.assertNotEqual(json.loads(row[0])['due_at'],json.loads(row[1])['due_at'])
    def test_identical_duplicate_is_one_event_and_raw_indices_stay_bound(self):
        b=dict(self.a,id=2);self.ingest([self.a,self.a,b],request_receipt={'synthetic':True})
        self.ingest([self.a,self.a,b],1)
        self.assertEqual(self.count(),2)
        rows=self.store.db.execute('select id,raw_index from assignment_bindings where run=? order by id',(self.stamp(0),)).fetchall()
        self.assertEqual(rows,[('1',0),('2',2)])
    def test_conflicting_duplicate_is_atomic_and_endpoint_reports_failure(self):
        self.ingest([self.a]);before=self.store.db.execute('select * from objects').fetchall()
        worker=Sync({},object(),self.store)
        worker.record_fetch('course_1','assignments',[self.a,dict(self.a,name='Other')],None,self.stamp(1))
        self.assertEqual(self.store.db.execute('select * from objects').fetchall(),before)
        self.assertEqual(self.count(),1);self.assertEqual(worker.errors[0][2],'conflicting_source_identity')
    def test_conflicting_fetch_does_not_return_rejected_rows_to_collectors(self):
        class FakeAPI:
            def get(api,path,params=None):return [self.a,dict(self.a,name='Conflict')]
        worker=Sync({},FakeAPI(),self.store)
        with patch('sync.ensure_awake',return_value=None):
            self.assertIsNone(worker.fetch('course_1','assignments','courses/1/assignments'))
        self.assertEqual(self.count(),0);self.assertEqual(worker.errors[0][2],'conflicting_source_identity')
    def test_source_absence_is_retained_unknown_and_return_is_one_event(self):
        self.ingest([self.a]);self.ingest([],1,complete=False);self.assertEqual(self.count(),1)
        self.ingest([],2);self.ingest([],3)
        body,state,reason=self.store.db.execute('select body,state,reason from objects').fetchone()
        self.assertEqual(json.loads(body),self.a);self.assertEqual((state,reason),('missing','unknown'))
        self.assertEqual(self.count(),2);self.ingest([self.a],4);self.ingest([self.a],5)
        self.assertEqual(self.count(),3)
    def test_explicit_hidden_deleted_retain_local_history(self):
        self.ingest([self.a]);self.ingest([dict(self.a,hidden=True)],1)
        self.assertEqual(self.store.db.execute('select state from objects').fetchone()[0],'hidden')
        self.ingest([dict(self.a,workflow_state='deleted')],2)
        self.assertEqual(self.store.db.execute('select state from objects').fetchone()[0],'deleted')
        self.assertEqual(self.count(),3)
    def test_sqlite_failure_rolls_back_then_exact_retry_succeeds(self):
        self.ingest([self.a]);self.store.db.execute("CREATE TRIGGER fault BEFORE INSERT ON observation_times WHEN NEW.run='"+self.stamp(1)+"' BEGIN SELECT RAISE(ABORT,'offline fault'); END")
        with self.assertRaises(sqlite3.IntegrityError):self.ingest([dict(self.a,name='Revised')],1)
        self.assertEqual(self.count(),1);self.assertEqual(self.store.objects('course_1','assignments')[0],self.a)
        self.store.db.execute('drop trigger fault');self.ingest([dict(self.a,name='Revised')],1)
        self.assertEqual(self.count(),2)
    def test_failed_endpoint_keeps_other_success_and_last_success_until_recovery(self):
        worker=Sync({},object(),self.store)
        worker.record_fetch('course_1','assignments',[self.a],None,self.stamp(0))
        worker.record_fetch('course_1','announcements',[{'id':3,'title':'Notice','posted_at':self.stamp(-50)}],None,self.stamp(1))
        worker.record_fetch('course_1','assignments',None,'network_error',self.stamp(2))
        status,last=self.store.db.execute("select status,last_success from endpoints where name='assignments'").fetchone()
        self.assertEqual((status,last),('network_error',self.stamp(0)));self.assertEqual(self.count(),2)
        worker.record_fetch('course_1','assignments',[self.a],None,self.stamp(3));self.assertEqual(self.count(),2)
        self.assertEqual(self.store.db.execute("select status from endpoints where name='announcements'").fetchone()[0],'ok')
    def test_user_state_notes_acknowledgements_and_targets_survive_updates(self):
        users=UserStore(self.root);key='course_1/assignments/1'
        state=dict(status='doing',personal_due=2050000000,personal_due_override=True,note='My plan',snooze_until=2050000100)
        users.save_state(key,state);users.set_setting('seen_changes',['semantic-event'])
        with users.db() as db:db.execute('insert into notes values(?,?,?,?)',('lecture','segment','note',1))
        self.ingest([self.a]);self.ingest([dict(self.a,due_at=None)],1);self.ingest([],2)
        fresh=UserStore(self.root);self.assertEqual(fresh.task_states()[key],state)
        self.assertEqual(fresh.setting('seen_changes'),['semantic-event'])
        with fresh.db() as db:self.assertEqual(db.execute('select body from notes').fetchone()[0],'note')
    def test_file_metadata_revision_changes_preserve_all_downloads(self):
        from local_files import version
        meta=dict(id=9,filename='question.pdf',size=2,updated_at=self.stamp(0))
        self.store.ingest('course_1','files',[meta],self.stamp(0));revision=version(meta)
        self.store.db.execute('insert into downloads values(?,?,?,?,?)',('course_1','9',revision,'/fictional/retained.pdf','a'*64));self.store.db.commit()
        changed=dict(meta,filename='new-question.pdf',size=3,updated_at=self.stamp(1))
        self.store.ingest('course_1','files',[changed],self.stamp(1));self.store.ingest('course_1','files',[changed],self.stamp(2))
        self.assertNotEqual(version(changed),revision);self.assertEqual(self.count(),2)
        self.assertEqual(self.store.db.execute('select count(*) from downloads').fetchone()[0],1)
    def test_failed_checkpoint_cannot_reuse_prior_success_even_after_restart(self):
        cp=Checkpoint(self.root,'first',clock=lambda:self.clock);cp.complete_scope('course_1',{},[])
        cp.complete_scope('course_1',{},[('course_1','files','network_error')])
        self.assertIsNone(Checkpoint(self.root,'second',clock=lambda:self.clock).reuse('course_1',{}))
    def test_interrupted_recollection_invalidates_before_callback(self):
        worker=Sync({},object(),self.store,resume=True);cp=worker.checkpoint
        cp.complete_scope('course_1',{'revision':1},[])
        def interrupted():raise Deferred('synthetic sleep')
        with patch('sync.ensure_awake',return_value=None),self.assertRaises(Deferred):
            worker.scope_work('course_1',{'revision':2},interrupted)
        self.assertIsNone(Checkpoint(self.root,'restart').reuse('course_1',{'revision':1}))
    def test_sleep_gap_defers_and_open_lid_later_checks_missed_slot(self):
        wall=[100,500,501];mono=[100,101,102]
        guard=PowerGuard(probe=lambda:'open',wall=lambda:wall.pop(0),monotonic=lambda:mono.pop(0))
        self.assertEqual(guard.check(),'open')
        with self.assertRaises(Deferred):guard.check()
        self.assertEqual(guard.check(),'open')
        class Clock(dt.datetime):
            @classmethod
            def now(cls,tz=None):return cls(2035,1,2,10,1,tzinfo=dt.timezone.utc)
        with patch('sync.dt.datetime',Clock):
            slot,needed=due(self.root);self.assertTrue(needed)
            mark_attempt(self.root,slot,'deferred',[],run_id='sleep')
            retry=json.loads((self.root/'RETRY_STATE.json').read_text());self.assertIsNotNone(retry['retry_at'])
            self.assertFalse(due(self.root)[1])
        (self.root/'last_attempt_slot.txt').write_text(self.stamp(-120))
        with patch('sync.dt.datetime',Clock):self.assertTrue(due(self.root)[1])
    def test_unconditional_names_survive_conditional_code_tail(self):
        text='Submission. Submit final.json and summary.md, plus your own code only if used.'
        found=requirements(text)
        self.assertEqual([q['quote'] for q in found['deliverables']],['Submit final.json and summary.md'])
        self.assertFalse(requirements('If needed, submit final.json.')['deliverables'])
        self.assertFalse(requirements('Do not submit final.json.')['deliverables'])
    def test_publication_observation_and_content_edit_clocks_stay_distinct(self):
        published=self.stamp(-100);notice=dict(id=3,title='Notice',message='Before',posted_at=published)
        self.store.ingest('course_1','announcements',[notice],self.stamp(0))
        self.store.ingest('course_1','announcements',[dict(notice,message='After')],self.stamp(2))
        self.store.ingest('course_1','announcements',[dict(notice,message='After')],self.stamp(3))
        times=source_times(self.store.db)['course_1/announcements/3']
        self.assertEqual(times['source_published_at'],published)
        self.assertEqual(times['first_seen_at'],self.stamp(0));self.assertEqual(times['confirmed_content_change_at'],self.stamp(2))
        self.assertEqual(times['last_observed_at'],self.stamp(3))

if __name__=='__main__':unittest.main()
