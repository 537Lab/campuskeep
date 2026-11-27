"""P1 execution guard around the frozen recovery core, synthetic state only."""
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'tests')]
from test_long_task_recovery import canonical_contract,FakeGateway,observation
from task_recovery.core import Recovery


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='ck-p1-guard-',dir=os.environ['TMPDIR'])
        self.root=Path(self.tmp.name).resolve()
        self.artifact=self.root/'checkpoint.txt';self.artifact.write_text('synthetic checkpoint')
        self.c=canonical_contract();self.c['journal_path']=str(self.root/'journal.sqlite3')
        self.c['checkpoint']['sha256']=hashlib.sha256(self.artifact.read_bytes()).hexdigest()
        self.state=self.root/'state.json';self.save()
        self.r=Recovery(self.state,self.root/'journal.sqlite3',clock=lambda:1000)
        self.g=FakeGateway(self.root/'gateway.sqlite3')
        result=self.r.tick(self.g,observation());self.sid=result['submission_id']
        with self.r.db() as db:self.row=dict(db.execute('SELECT * FROM delivery').fetchone())
        self.context={'observed_at':1000,'target':dict(self.c['target']),'writer_inventory_complete':True,
            'writers':[self.c['target']['session']],'authorization':'GRANTED','review':'PASS',
            'gui_required':False,'screen_locked':False,'guard_registered':True,
            'writer_label':self.c['writer'],
            'execution_admission_id':self.row['admission_id'],'execution_status':'started',
            'execution_generation':1,'open_prompts':[]}
    def save(self):self.state.write_text(json.dumps({'product_lead':{'long_task_recovery':self.c}}))
    def tearDown(self):self.tmp.cleanup()
    def module(self):
        self.assertTrue((ROOT/'tools/task_recovery/guard.py').is_file(),'P1 execution Guard absent')
        return importlib.import_module('task_recovery.guard')
    def guard(self):
        return self.module().ExecutionGuard(self.r,lambda:dict(self.context),lambda:self.artifact.read_bytes(),
            session=self.c['target']['session'],claimant='synthetic-executor-generation1',expected_generation=1)

    def test_unknown_execution_generation_lease_or_approval_cannot_start_effects(self):
        for key,value,expected in [('execution_status','unknown','REVIEW_REQUIRED'),
                ('execution_generation',2,'REVIEW_REQUIRED'),('open_prompts',['pending'],'WAITING_AUTH')]:
            with self.subTest(key=key):
                prior=self.context[key];self.context[key]=value
                self.assertEqual(self.guard().start(self.sid,self.row['token'])['decision'],expected)
                self.context[key]=prior
        with self.r.db() as db,db:db.execute('UPDATE delivery SET expires=900')
        self.assertEqual(self.guard().start(self.sid,self.row['token'])['decision'],'REVIEW_REQUIRED')

    def test_changed_checkpoint_writer_budget_and_locked_gui_stop_before_callback(self):
        guard=self.guard();calls=[]
        base=dict(self.context)
        cases=[('writers',['foreign-writer'],'REVIEW_REQUIRED'),('authorization','PENDING','WAITING_AUTH'),
               ('review','PENDING','REVIEW_REQUIRED'),('guard_registered',False,'REVIEW_REQUIRED'),
               ('observed_at',900,'REVIEW_REQUIRED')]
        for key,value,expected in cases:
            self.context=dict(base);self.context[key]=value
            self.assertEqual(guard.perform(self.sid,self.row['token'],'safe','SOURCE_EDIT','a'*64,lambda:calls.append(1))['decision'],expected)
        self.context=dict(base);self.context.update(gui_required=True,screen_locked=True)
        self.assertEqual(guard.start(self.sid,self.row['token'])['decision'],'WAITING_GUI')
        self.context=dict(base);self.artifact.write_text('changed-without-authorized-checkpoint')
        self.assertEqual(guard.start(self.sid,self.row['token'])['decision'],'REVIEW_REQUIRED')
        self.assertEqual(calls,[])

    def test_unknown_prior_effect_cannot_be_bypassed_by_using_a_new_operation_id(self):
        guard=self.guard();calls=[]
        def uncertain():calls.append('started');raise TimeoutError('synthetic lost effect receipt')
        first=guard.perform(self.sid,self.row['token'],'first','SOURCE_EDIT','a'*64,uncertain)
        self.assertEqual(first['decision'],'REVIEW_REQUIRED')
        second=guard.perform(self.sid,self.row['token'],'renamed','SOURCE_EDIT','a'*64,lambda:calls.append('BAD'))
        self.assertEqual(second['decision'],'REVIEW_REQUIRED')
        self.assertEqual(calls,['started'])

    def test_process_exit_after_effect_leaves_durable_unknown_and_no_replay(self):
        import subprocess
        context_file=self.root/'context.json';context_file.write_text(json.dumps(self.context))
        code="""import sys,pathlib,json,os
R=pathlib.Path(sys.argv[1]);root=pathlib.Path(sys.argv[2]);sys.path.insert(0,str(R/'tools'))
from task_recovery.core import Recovery
from task_recovery.guard import ExecutionGuard
r=Recovery(root/'state.json',root/'journal.sqlite3',clock=lambda:1000)
g=ExecutionGuard(r,lambda:json.loads((root/'context.json').read_text()),lambda:(root/'checkpoint.txt').read_bytes(),session=sys.argv[5],claimant='synthetic-executor-generation1',expected_generation=1)
g.cutpoint=lambda stage:os._exit(73) if stage=='EFFECT_RETURNED' else None
def effect():(root/'one-effect.txt').write_text('ONE');return {'synthetic':True}
g.perform(sys.argv[3],sys.argv[4],'crash-op','SOURCE_EDIT','a'*64,effect)
"""
        run=subprocess.run([sys.executable,'-B','-c',code,str(ROOT),str(self.root),self.sid,self.row['token'],self.c['target']['session']],
                           capture_output=True,text=True,timeout=15)
        self.assertEqual(run.returncode,73,run.stderr)
        self.assertEqual((self.root/'one-effect.txt').read_text(),'ONE')
        calls=[]
        result=self.guard().perform(self.sid,self.row['token'],'crash-op','SOURCE_EDIT','a'*64,lambda:calls.append('BAD'))
        self.assertEqual(result['decision'],'REVIEW_REQUIRED')
        self.assertEqual(calls,[])

    def _terminal_race(self,state):
        guard=self.guard();calls=[]
        def race(stage):
            if stage=='INTENT_PERSISTED':
                self.c['state']=state;self.save()
                seen=self.r.tick(None,{})
                self.assertEqual(seen['decision'],state)
                self.c['state']='WAITING_QUOTA';self.save()
        guard.cutpoint=race
        result=guard.perform(self.sid,self.row['token'],'stopped-op','SOURCE_EDIT','a'*64,lambda:calls.append('BAD'))
        self.assertIn(result['decision'],['REVOKED','REVIEW_REQUIRED'])
        self.assertEqual(calls,[])
        self.assertEqual(self.r.tick(self.g,observation())['decision'],'REVOKED')
    def test_STOP_during_guarded_effect_preparation_is_sticky(self):self._terminal_race('STOPPED')
    def test_COMPLETED_during_guarded_effect_preparation_is_sticky(self):self._terminal_race('COMPLETED')

    def test_official_hook_contract_blocks_faults_wrong_session_and_unguarded_tools(self):
        m=self.module();self.assertTrue(hasattr(m,'register_guard_hooks'),'P1 hook adapter absent')
        callbacks={}
        api=type('API',(),{'register_hook':lambda owner,name,callback,**kw:callbacks.update({name:callback})})()
        m.register_guard_hooks(api,self.guard(),self.sid,self.row['token'])
        self.assertEqual(set(callbacks),{'pre_llm_call','pre_tool_call'})
        self.assertIsNone(callbacks['pre_llm_call'](session_id=self.c['target']['session'],model=self.c['target']['model']))
        for result in [callbacks['pre_llm_call'](session_id='unrelated',model=self.c['target']['model']),
                       callbacks['pre_llm_call'](session_id=self.c['target']['session'],model='auto-fast-model'),
                       callbacks['pre_tool_call'](session_id=self.c['target']['session'],tool_name='terminal',args={})]:
            self.assertEqual(result['action'],'block');self.assertTrue(result['message'])
        self.context['authorization']='PENDING'
        result=callbacks['pre_tool_call'](session_id=self.c['target']['session'],tool_name='recovery_guarded_operation',args={})
        self.assertEqual(result['action'],'block')
        failing=self.guard();failing.context_reader=lambda:(_ for _ in ()).throw(RuntimeError('synthetic host failure'))
        other={};api2=type('API',(),{'register_hook':lambda owner,name,callback,**kw:other.update({name:callback})})()
        m.register_guard_hooks(api2,failing,self.sid,self.row['token'])
        self.assertEqual(other['pre_llm_call'](session_id=self.c['target']['session'],model=self.c['target']['model'])['action'],'block')

    def test_epoch_change_during_second_host_read_is_denied_after_lease_claim(self):
        guard=self.guard();calls=[]
        def read():
            calls.append(1)
            if len(calls)==2:self.c['epoch']+=1;self.save()
            return dict(self.context)
        guard.context_reader=read
        self.assertEqual(guard.start(self.sid,self.row['token'])['decision'],'REVIEW_REQUIRED')
        self.assertEqual(len(calls),2)

    def test_host_observation_expired_during_checkpoint_IO_never_authorizes_effect(self):
        now=[1000.0];self.r.clock=lambda:now[0];guard=self.guard();effects=[]
        def context():
            sample=dict(self.context);sample['observed_at']=now[0];return sample
        def checkpoint():now[0]+=6;return self.artifact.read_bytes()
        guard.context_reader=context;guard.checkpoint_reader=checkpoint
        result=guard.perform(self.sid,self.row['token'],'aged-context','SOURCE_EDIT','a'*64,lambda:effects.append(1))
        self.assertEqual(result['decision'],'REVIEW_REQUIRED')
        self.assertEqual(effects,[])

    def _terminal_published_during_final_canonical_IO(self,state):
        guard=self.guard();original=self.r.contract;armed=[False];fired=[False];reads=[0];effects=[];signals=[]
        def contract():
            captured=original()
            if armed[0] and not fired[0]:
                reads[0]+=1
                if reads[0]==2:
                    fired[0]=True;self.c['state']=state;self.save()
                    signals.append(self.r.tick(None,{}))
                    self.c['state']='WAITING_QUOTA';self.save()
            return captured
        self.r.contract=contract
        guard.cutpoint=lambda stage:armed.__setitem__(0,True) if stage=='INTENT_PERSISTED' else None
        result=guard.perform(self.sid,self.row['token'],'terminal-final-IO','SOURCE_EDIT','a'*64,lambda:effects.append(1))
        self.assertTrue(fired[0]);self.assertEqual(signals[0]['reason'],'terminal_signal_persisted_writer_busy')
        self.assertIn(result['decision'],['REVOKED','REVIEW_REQUIRED'])
        self.assertEqual(effects,[])
        with self.r.db() as db:self.assertTrue(self.r._is_revoked(db,self.c))
    def test_STOP_published_during_final_canonical_IO_vetoes_effect(self):
        self._terminal_published_during_final_canonical_IO('STOPPED')
    def test_COMPLETED_published_during_final_canonical_IO_vetoes_effect(self):
        self._terminal_published_during_final_canonical_IO('COMPLETED')

    def test_every_effect_rechecks_gates_and_dangerous_operations_are_never_run(self):
        guard=self.guard(); calls=[]
        self.assertTrue(hasattr(guard,'perform'),'P1 per-effect guard absent')
        self.assertEqual(guard.start(self.sid,self.row['token'])['decision'],'GUARD_CLEAR')
        for status,expected in [('WAITING_GUI','WAITING_GUI'),('WAITING_AUTH','WAITING_AUTH'),
                                ('REVIEW_REQUIRED','REVIEW_REQUIRED')]:
            self.c['state']=status;self.save()
            result=guard.perform(self.sid,self.row['token'],'same-op','SOURCE_EDIT','a'*64,lambda:calls.append('BAD'))
            self.assertEqual(result['decision'],expected)
        self.c['state']='WAITING_QUOTA';self.save()
        for kind in ['COMMIT','PUBLISH','AUTHORIZE','GUI','DELETE_DATA','ARBITRARY_SHELL']:
            self.assertEqual(guard.perform(self.sid,self.row['token'],kind,kind,'a'*64,lambda:calls.append('BAD'))['decision'],
                             'REVIEW_REQUIRED')
        self.assertEqual(calls,[])

    def test_completed_effect_is_not_executed_twice_and_changed_payload_is_conflict(self):
        guard=self.guard(); calls=[]
        self.assertTrue(hasattr(guard,'perform'),'P1 per-effect guard absent')
        args=(self.sid,self.row['token'],'safe-write','SOURCE_EDIT','a'*64)
        first=guard.perform(*args,lambda:(calls.append('one') or {'result':'synthetic'}))
        self.assertEqual(first['decision'],'EFFECT_COMPLETED')
        self.assertEqual(guard.perform(*args,lambda:calls.append('two'))['decision'],'ALREADY_DONE')
        changed=guard.perform(self.sid,self.row['token'],'safe-write','SOURCE_EDIT','b'*64,lambda:calls.append('bad'))
        self.assertEqual(changed['decision'],'REVIEW_REQUIRED')
        self.assertEqual(calls,['one'])

    def test_start_checks_bound_environment_checkpoint_and_acquires_original_lease(self):
        guard=self.guard()
        result=guard.start(self.sid,self.row['token'])
        self.assertEqual(result['decision'],'GUARD_CLEAR')
        with self.r.db() as db:row=dict(db.execute('SELECT * FROM delivery').fetchone())
        self.assertEqual(row['phase'],'CLAIMED')
        self.assertEqual(row['owner'],self.c['target']['session'])
        self.assertEqual(row['claimant'],'synthetic-executor-generation1')


if __name__=='__main__':unittest.main(verbosity=2)
