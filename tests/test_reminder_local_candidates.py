"""Disposable real-shape local state; never network or real account data."""
import copy
import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import reminder_local_candidates as local
import reminder_policy as policy
import reminder_preferences as prefs
from workbench_server import Workbench


def fixture(root, now=None):
    now = now or time.time();at=dt.datetime.fromtimestamp(now,dt.timezone.utc).isoformat()
    gen={'id':'local-test-generation','status':'success','at':at,'started_at':at,'valid_run_ids':['local-test-generation']}
    run={'source_generation_id':gen['id'],'status':'success','at':at}
    proof={'source_generation_id':gen['id'],'endpoint':'assignments','status':'current','confirmed_in_generation':True,'trust_status':'CURRENT',**{k:at for k in ('checked','last_success','observation_at','item_last_seen')}}
    index={'source_generation':dict(gen,verified=True),'items':[],'source_health':[], 'courses':[]}
    for cid in ('42','43'):
        index['courses'].append({'scope':'course_'+cid,'course_id':cid,'course_name':'Local Course '+cid,'course':'SAME1001'})
        index['source_health'].append({'scope':'course_'+cid,'endpoint':'assignments','status':'ok','checked':at,'last_success':at})
        index['items'].append({'key':'course_'+cid+'/assignments/2','kind':'assignments','title':'Local assignment '+cid,'course':'SAME1001','text':'submit required','assessment':{'points_possible':10},'last_seen':at,'source_confirmation':dict(proof),'submission_confirmation':dict(proof),'submission':{'workflow_state':'unsubmitted'},'enrollments':[{'enrollment_state':'active'}], 'course_state':'available','due_at':at})
    root.mkdir(parents=True,exist_ok=True);(root/'assistant_shared').mkdir(exist_ok=True)
    (root/'SOURCE_GENERATION.json').write_text(json.dumps(gen));(root/'RUN_RESULT.json').write_text(json.dumps(run))
    (root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(index))
    with sqlite3.connect(root/'workbench.sqlite3') as db:
        db.executescript('CREATE TABLE IF NOT EXISTS task_state(key TEXT PRIMARY KEY,body TEXT,updated REAL);CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,body TEXT);')
        for i in index['items']:
            db.execute('INSERT OR REPLACE INTO task_state VALUES(?,?,?)',(i['key'],json.dumps({'personal_due':now+86400,'personal_due_override':True,'native_enabled':True}),now))
        db.execute('INSERT OR REPLACE INTO task_state VALUES(?,?,?)',('manual/test',json.dumps({'title':'Personal local task','status':'todo','native_enabled':True,'due_epoch':now+3600}),now))
    return index,now

class LocalCandidates(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.index,self.now=fixture(self.root);self.values=copy.deepcopy(policy.DEFAULTS)
    def write(self): (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(self.index))
    def result(self,now=None):return local.inventory(self.root,self.values,now=self.now if now is None else now)
    def state(self,key,**values):
        with sqlite3.connect(self.root/'workbench.sqlite3') as db:
            old=json.loads(db.execute('SELECT body FROM task_state WHERE key=?',(key,)).fetchone()[0]);old.update(values)
            db.execute('UPDATE task_state SET body=? WHERE key=?',(json.dumps(old),key))
    def test_real_mapping_multiple_courses_and_names(self):
        result=self.result();self.assertEqual(result['dataset'],'REAL_LOCAL');self.assertEqual(result['data_status'],'CURRENT')
        self.assertEqual((result['total'],result['included'],result['excluded']),(3,3,0))
        self.assertEqual([c['id'] for c in result['courses']],['42','43']);self.assertEqual(result['course_list_status'],'UNKNOWN')
        self.assertEqual({i['course'] for i in result['items'] if i['kind']=='canvas'},{'Local Course 42','Local Course 43'})
        self.assertTrue(all(i['category']=='graded' for i in result['items'] if i['kind']=='canvas'))
    def test_course_exclusion_persistence_and_absent_saved_id(self):
        with patch('ui_preferences.base_dir',return_value=self.root):
            self.values['excluded_course_ids']=['43','99'];prefs.save({'values':self.values,'revision':prefs.snapshot()['revision']})
            self.values=prefs.snapshot()['values'];self.assertEqual(self.values['excluded_course_ids'],['43','99'])
        result=self.result();self.assertEqual(result['included'],2)
        self.assertEqual(result['reason_counts']['course'],1)
    def test_stale_unknown_and_degraded_with_switches_disabled(self):
        self.values.update(exclude_submitted=False,exclude_local_done=False)
        result=self.result(self.now+7*3600);self.assertEqual(result['data_status'],'STALE');self.assertEqual(result['included'],1)
        self.assertTrue(all('source_unknown' in i['reasons'] for i in result['items'] if i['kind']=='canvas'))
        (self.root/'RUN_RESULT.json').write_text('{}');result=self.result();self.assertEqual(result['data_status'],'UNKNOWN');self.assertEqual(result['included'],1)
        fixture(self.root,self.now)
        for name in ('SOURCE_GENERATION','RUN_RESULT'):
            p=self.root/(name+'.json');v=json.loads(p.read_text());v['status']='partial_failure';p.write_text(json.dumps(v))
        self.index['source_generation']['status']='partial_failure';self.write();result=self.result()
        self.assertEqual(result['data_status'],'DEGRADED');self.assertEqual(result['included'],1)
    def test_submission_and_manual_completion_separate(self):
        self.index['items'][0]['submission']['workflow_state']='submitted';self.write()
        self.state('course_43/assignments/2',status='done')
        result=self.result();self.assertEqual(result['included'],1)
        a,b=result['items'][:2];self.assertIn('submitted',a['reasons']);self.assertNotIn('local_done',a['reasons'])
        self.assertIn('local_done',b['reasons']);self.assertNotIn('submitted',b['reasons'])
        self.values['exclude_local_done']=False;self.assertEqual(self.result()['included'],2)
    def test_submission_clock_independent_and_not_waivable(self):
        self.index['items'][0]['submission_confirmation']['checked']='2020-01-01T00:00:00+00:00';self.write()
        self.values['exclude_submitted']=False;result=self.result()
        self.assertIn('submission_unknown',result['items'][0]['reasons']);self.assertEqual(result['items'][0]['submission_trust'],'UNKNOWN')
    def test_unverified_canvas_dates_and_cached_authority_blocked(self):
        self.state('course_42/assignments/2',personal_due=None,personal_due_override=False)
        self.index['items'][0].update(deadline_authoritative=True,due_basis='effective_user_due');self.write()
        with patch('deadline_authority.at_read',side_effect=AssertionError('No DDL authority')):
            result=self.result()
        self.assertIn('date_unknown',result['items'][0]['reasons']);self.assertEqual(result['included'],2)
    def test_positive_points_cannot_be_demoted(self):
        with sqlite3.connect(self.root/'workbench.sqlite3') as db:db.execute('INSERT INTO settings VALUES(?,?)',('content_priorities',json.dumps({'course_42/assignments/2':'optional'})))
        self.assertEqual(self.result()['items'][0]['category'],'graded')
    def test_existing_generated_notice_goal(self):
        item=dict(self.index['items'][0],key='course_42/announcements/8',kind='announcements',title='Required exam venue change',assessment={},published_at=dt.datetime.fromtimestamp(self.now-3600,dt.timezone.utc).isoformat())
        item['source_confirmation']=dict(item['source_confirmation'],endpoint='announcements')
        self.index['items'].append(item);self.index['source_health'].append(dict(self.index['source_health'][0],endpoint='announcements'));self.write()
        self.assertEqual(self.result()['total'],3)
        h=local.content_hash(item);cache=self.root/'content_briefs';cache.mkdir()
        (cache/('v1_'+h+'.json')).write_text(json.dumps({'source_hash':h,'status':'ready','importance':'important','evidence_quotes':['exam'],'generated_at':dt.datetime.fromtimestamp(self.now-3600,dt.timezone.utc).isoformat(),'steps':['check']}))
        result=self.result();self.assertEqual(result['total'],4);self.assertEqual(result['included'],4)
    def test_no_example_fallback_missing_corrupt_nonobject(self):
        path=self.root/'assistant_shared/STUDY_INDEX.json'
        for value in ('invalid','[]','{}'):
            path.write_text(value)
            with patch('reminder_policy.examples',side_effect=AssertionError('No fallback')):result=self.result()
            self.assertEqual(result['dataset'],'LOCAL_UNAVAILABLE');self.assertIsNone(result['total'])
    def test_malformed_local_shapes_fail_closed(self):
        for value in ([],3,'invalid'):
            self.index['items'][0]['assessment']=value;self.write();self.assertFalse(self.result()['available'])
        self.index['items'][0]['assessment']={};self.write()
        with sqlite3.connect(self.root/'workbench.sqlite3') as db:db.execute('UPDATE task_state SET body=? WHERE key=?',('[]','manual/test'))
        self.assertFalse(self.result()['available'])
    def test_unsafe_database_fifo_alias_root_and_symlink_ancestor(self):
        p=self.root/'workbench.sqlite3';p.unlink();os.mkfifo(p);self.assertFalse(self.result()['available']);p.unlink()
        target=self.root/'secret';target.write_text('PRIVATE');p.symlink_to(target);self.assertFalse(self.result()['available']);p.unlink()
        os.link(target,p);self.assertFalse(self.result()['available']);p.unlink()
        alias=self.root/'alias';alias.symlink_to(self.root,target_is_directory=True)
        self.assertFalse(local.inventory(alias,self.values,now=self.now)['available'])
    def test_database_never_initialized_and_snapshot_no_mutation(self):
        before={p.relative_to(self.root):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.result();after={p.relative_to(self.root):p.read_bytes() for p in self.root.rglob('*') if p.is_file()};self.assertEqual(before,after)
        (self.root/'workbench.sqlite3').unlink();self.assertFalse(self.result()['available']);self.assertFalse((self.root/'workbench.sqlite3').exists())
    def test_committed_live_wal_state_included_without_touching_shm(self):
        db=sqlite3.connect(self.root/'workbench.sqlite3');self.addCleanup(db.close)
        db.execute('PRAGMA journal_mode=WAL');db.execute('UPDATE task_state SET body=? WHERE key=?',(json.dumps({'title':'WAL personal task','status':'done','native_enabled':True,'due_epoch':self.now+3600}),'manual/test'));db.commit()
        paths=[self.root/('workbench.sqlite3'+suffix) for suffix in ('','-wal','-shm')]
        before=[(p.stat().st_mtime_ns,p.read_bytes()) for p in paths]
        result=self.result();self.assertEqual(result['included'],2);self.assertIn('local_done',result['items'][-1]['reasons'])
        self.assertEqual(before,[(p.stat().st_mtime_ns,p.read_bytes()) for p in paths])
    def test_concurrent_source_and_state_change_unavailable_no_retry(self):
        with patch.object(local,'completed_generation',side_effect=[local.completed_generation(self.root),{'id':'changed'}]):self.assertFalse(self.result()['available'])
        original=local.personal_state
        def changed(root):
            value=original(root);self.state('manual/test',status='done');return value
        with patch.object(local,'personal_state',side_effect=changed):self.assertFalse(self.result()['available'])
    def test_preview_whitelist_and_no_external_operations(self):
        wb=Workbench.__new__(Workbench);wb.root=self.root;wb.token='test-nonce'
        with patch('ui_preferences.base_dir',return_value=self.root),patch('settings.load_config',side_effect=AssertionError('config')),patch('native_reminders.Bridge.call',side_effect=AssertionError('native')),patch('socket.socket',side_effect=AssertionError('network')),patch('subprocess.run',side_effect=AssertionError('process')):
            result=wb.reminders_preview();self.assertEqual(result['dataset'],'REAL_LOCAL')
        self.assertNotIn(str(self.root),json.dumps(result));self.assertFalse(result['external_writes'])
    def test_empty_local_inventory_honest_and_policy_unknown(self):
        self.index['items']=[];self.write()
        with sqlite3.connect(self.root/'workbench.sqlite3') as db:db.execute('DELETE FROM task_state')
        result=self.result();self.assertTrue(result['available']);self.assertEqual(result['total'],0)
        fixture(self.root,self.now);result=local.inventory(self.root,None,now=self.now);self.assertEqual(result['included'],0)
        self.assertEqual(result['reason_counts'],{'policy_unknown':3})

    def test_invalid_source_keys_and_duplicates_fail_closed(self):
        original=copy.deepcopy(self.index)
        for key in ('bogus/assignments/2','course_42/announcements/2','course_0/assignments/2'):
            self.index=copy.deepcopy(original);self.index['items'][0]['key']=key;self.write();self.assertFalse(self.result()['available'])
        self.index=copy.deepcopy(original);self.index['items'].append(copy.deepcopy(self.index['items'][0]));self.write();self.assertFalse(self.result()['available'])
    def test_group_course_identity_never_implicitly_selected(self):
        self.index['items'][0]['key']='group_42/assignments/2';self.index['source_health'][0]['scope']='group_42';self.write()
        with sqlite3.connect(self.root/'workbench.sqlite3') as db:db.execute('UPDATE task_state SET key=? WHERE key=?',('group_42/assignments/2','course_42/assignments/2'))
        row=self.result()['items'][0];self.assertIn('course_unknown',row['reasons']);self.assertFalse(row['included'])
    def test_invalid_personal_state_types_fail_closed(self):
        for field,value in (('status',[]),('native_enabled',1),('personal_due_override',[]),('personal_due',True),('snooze_until',float('nan')),('due_epoch','future')):
            fixture(self.root,self.now);self.state('manual/test',**{field:value});self.assertFalse(self.result()['available'])

    def test_cached_important_notice_preserves_existing_default_enablement(self):
        item=dict(self.index['items'][0],key='course_42/announcements/8',kind='announcements',title='General local notice',text='',assessment={},published_at=dt.datetime.fromtimestamp(self.now-3600,dt.timezone.utc).isoformat())
        item['source_confirmation']=dict(item['source_confirmation'],endpoint='announcements')
        self.index['items'].append(item);self.index['source_health'].append(dict(self.index['source_health'][0],endpoint='announcements'));self.write()
        self.assertEqual(local.classify(item)['category'],'routine')
        cache=self.root/'content_briefs';cache.mkdir();h=local.content_hash(item)
        (cache/('v1_'+h+'.json')).write_text(json.dumps({'source_hash':h,'status':'ready','importance':'important','evidence_quotes':['action'],'generated_at':dt.datetime.fromtimestamp(self.now-3600,dt.timezone.utc).isoformat(),'steps':['review']}))
        result=self.result();self.assertEqual(result['total'],4);self.assertTrue(result['items'][2]['included']);self.assertEqual(result['items'][2]['category'],'important')
