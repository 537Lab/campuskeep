import sys,json,tempfile,unittest,time,threading,urllib.request,urllib.error
from contextlib import nullcontext
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'src'))
from workbench_store import Store,OFFSETS
from change_feed import project,coalesce
from native_reminders import Bridge
from reminder_export_test_support import authorize_fake_bridge
from workbench_server import Workbench,Handler
from http.server import ThreadingHTTPServer
class Core(unittest.TestCase):
 def setUp(self):
  # Canonicalize only this disposable fixture: macOS /var is a symlink and
  # the production no-symlink policy/inventory guard must remain strict.
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.store=Store(self.root)
  (self.root/'assistant_shared').mkdir();self.due=time.time()+15*86400
  self.item={'key':'course_1/assignments/2','kind':'assignments','title':'Test','course':'209901DEMO1001','due_at':time.strftime('%Y-%m-%dT%H:%M:%S+00:00',time.gmtime(self.due)),'submission':{'workflow_state':'unsubmitted'},'submission_confirmation':{'status':'current','confirmed_in_generation':True},'source_confirmation':{'status':'current','confirmed_in_generation':True},'actionability_status':'actionable','due_basis':'canvas_due_at_unverified_for_user','due_basis_label':'Canvas 课程默认日期；个人/section/group 适用性待核实。','enrollments':[{'enrollment_state':'active'}]}
  self.stamp=time.strftime('%Y-%m-%dT%H:%M:%S+00:00',time.gmtime())
  self.write_index([self.item])
 def write_index(self,items):
  generation={'id':self.stamp,'at':self.stamp,'status':'success','verified':True,'valid_run_ids':[self.stamp]}
  (self.root/'SOURCE_GENERATION.json').write_text(json.dumps(generation))
  (self.root/'RUN_RESULT.json').write_text(json.dumps({'source_generation_id':self.stamp,'status':'success','at':self.stamp}))
  health=[]
  for item in items:
   item['last_seen']=self.stamp
   item['freshness']={'status':'ok','checked':self.stamp,'last_success':self.stamp}
   for field in ('source_confirmation','submission_confirmation'):
    if field=='submission_confirmation' and item.get('kind')!='assignments':continue
    item[field]={'status':'current','confirmed_in_generation':True,'source_generation_id':self.stamp,
                 'endpoint':item['kind'],'checked':self.stamp,'last_success':self.stamp,
                 'observation_at':self.stamp,'item_last_seen':self.stamp}
   row=dict(item['freshness'],scope=item['key'].split('/')[0],endpoint=item['kind'])
   if row not in health:health.append(row)
  (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps({'items':items,'courses':[], 'source_generation':generation,'source_health':health}))
 def tearDown(self):self.tmp.cleanup()
 def test_metadata_is_not_alert(self):
  self.assertIsNone(project('course_1','assignments','2','updated',{'name':'Test','updated_at':'x','submission':{'preview_url':'x'}},{'name':'Test','updated_at':'y','submission':{'preview_url':'y'}}))
 def test_due_change_is_alert(self):
  c=project('course_1','assignment_2','2','updated',{'due_at':'x'},{'due_at':'y'})
  self.assertEqual(c['changed_fields'],['due_at']);self.assertEqual(c['kind'],'assignments')
 def test_assignment_group_not_misclassified_as_assignment(self):
  c=project('course_1','assignment_groups','3','updated',{'group_weight':10},{'group_weight':20});self.assertEqual(c['kind'],'assignment_groups');self.assertEqual(c['changed_fields'],['group_weight'])
 def test_referenced_file_change_is_projected_as_original_file_id(self):
  c=project('course_1','referenced_file_81','81','new',None,{'id':81,'filename':'lecture.pdf','display_name':'Lecture notes','size':10})
  self.assertEqual((c['kind'],c['object_id'],c['key']),('files','81','course_1/files/81'))
 def test_news_coalesces_one_assignment_but_keeps_each_due_and_submission_event(self):
  a1=project('course_1','assignment_2','2','updated',{'name':'Essay','due_at':'2035-04-01T00:00:00Z'},{'name':'Essay','due_at':'2035-04-02T00:00:00Z'})
  a1.update(id='a1',observed_at='2035-03-20T00:00:00Z',published_at='2035-03-01T00:00:00Z',course='DEMO1001')
  a2=project('course_1','assignment_2','2','updated',{'name':'Essay','due_at':'2035-04-02T00:00:00Z'},{'name':'Essay','due_at':'2035-04-03T00:00:00Z'})
  a2.update(id='a2',observed_at='2035-03-21T00:00:00Z',published_at='2035-03-01T00:00:00Z',course='DEMO1001')
  sub=project('course_1','submission_2','99','updated',{'assignment_id':2,'workflow_state':'unsubmitted'},{'assignment_id':2,'workflow_state':'submitted'})
  sub.update(id='s1',observed_at='2035-03-22T00:00:00Z',course='DEMO1001')
  other=project('course_1','assignment_8','8','updated',{'name':'Lab','due_at':'2035-04-01T00:00:00Z'},{'name':'Lab','due_at':'2035-04-04T00:00:00Z'})
  other.update(id='a8',observed_at='2035-03-22T01:00:00Z',course='DEMO1001')
  folded=coalesce([a1,a2,sub,other]);essay=next(x for x in folded if x['group_key']=='course_1/assignment/2')
  self.assertEqual(len(folded),2);self.assertEqual(essay['event_ids'],['s1','a2','a1']);self.assertEqual(essay['change_count'],3)
  due=[e for e in essay['events'] if 'due_at' in e['changed_fields']]
  self.assertEqual([(e['before']['due_at'],e['after']['due_at']) for e in due],[('2035-04-02T00:00:00Z','2035-04-03T00:00:00Z'),('2035-04-01T00:00:00Z','2035-04-02T00:00:00Z')])
  self.assertEqual(essay['published_at'],'2035-03-01T00:00:00Z');self.assertEqual(essay['observed_at'],'2035-03-22T00:00:00Z')
 def test_group_read_state_keeps_per_event_history(self):
  from unittest.mock import patch
  first={'id':'e1','observed_at':'2035-03-20T00:00:00Z'};second={'id':'e2','observed_at':'2035-03-21T00:00:00Z'}
  group={'id':'e2','event_ids':['e2','e1'],'events':[second,first],'change_count':2}
  (self.root/'LAST_COMPLETED_RUN.json').write_text(json.dumps({'at':'2035-03-24T00:00:00Z'}))
  self.store.set_setting('seen_news',['e1'])
  with patch('workbench_server.feed',return_value=[group]),patch('workbench_server.history_snapshot',return_value=nullcontext(None)):rows=Workbench(self.root,self.root,'missing').news()
  self.assertFalse(rows[0]['read']);self.assertEqual(rows[0]['read_count'],1);self.assertEqual(rows[0]['unread_count'],1)
  self.assertEqual({e['id']:e['read'] for e in rows[0]['events']},{'e1':True,'e2':False})
 def test_transient_translation_retry_does_not_send_desktop_alert(self):
  from study_briefs import atomic
  wb=Workbench(self.root,self.root,'missing')
  calls=[]
  wb.bridge.call=lambda mode,payload=None:(calls.append(mode) or {'status':'notification_status' if mode=='notification_status' else 'accepted'})
  atomic(self.root/'BRIEFS_STATUS.json',{'status':'retry_wait','provider':'provider_alpha','reason':'automatic retry'})
  atomic(self.root/'desktop_outbox/translation-old.json',{'id':'translation-old','title':'中文解读需要处理','body':'old retry','at':time.time()})
  wb.deliver()
  self.assertNotIn('notify',calls)
  self.assertIn('translation-old',wb.store.setting('desktop_delivered',[]))
 def test_grade_change_is_relevant(self):
  c=project('course_1','submission_2','3','updated',{'assignment_id':2,'score':None},{'assignment_id':2,'score':80});self.assertIn('score',c['changed_fields']);self.assertTrue(c['source'].endswith('/assignments/2'))
 def test_positive_score_change_is_first_desktop_notification(self):
  from unittest.mock import patch
  from change_feed import notify_changes
  low={'id':'low','course':'CS1','title':'Reference','changed_fields':[],'kind':'announcements','after':{},'before':{}}
  high={'id':'high','course':'CS2','title':'Assignment','changed_fields':['points_possible'],'kind':'assignments','after':{'points_possible':10},'before':{}}
  with patch('change_feed.feed',return_value=[low,high]),patch('change_feed.enqueue',return_value=True) as out:
   self.assertTrue(notify_changes(self.root,['run']))
  self.assertIn('最高优先',out.call_args.args[1]);self.assertIn('CS2',out.call_args.args[2])
 def test_grouped_notification_uses_assignment_points_latest_due_and_source_event(self):
  from unittest.mock import patch
  from change_feed import notify_changes
  group={'id':'latest-submission','kind':'submissions','title':'Essay','course':'DEMO1001','changed_fields':['workflow_state'],'before':{},'after':{'assignment_id':2},
         'events':[{'id':'latest-submission','kind':'submissions','observed_at':'2035-03-24T03:00:00Z','changed_fields':['workflow_state'],'before':{},'after':{'assignment_id':2}},
                   {'id':'latest-ddl','kind':'assignments','observed_at':'2035-03-24T02:00:00Z','changed_fields':['due_at'],'before':{'due_at':'2035-04-02T00:00:00Z'},'after':{'due_at':'2035-04-03T00:00:00Z','points_possible':5}},
                   {'id':'older-ddl','kind':'assignments','observed_at':'2035-03-23T02:00:00Z','changed_fields':['due_at'],'before':{'due_at':'2035-04-01T00:00:00Z'},'after':{'due_at':'2035-04-02T00:00:00Z','points_possible':5}}]}
  with patch('change_feed.feed',return_value=[group]),patch('change_feed.enqueue',return_value=True) as out:
   self.assertTrue(notify_changes(self.root,['run']))
  self.assertIn('最高优先',out.call_args.args[1]);self.assertIn('DDL → 2035-04-03T08:00:00+08:00',out.call_args.args[2])
  self.assertEqual(out.call_args.args[3],'news?event=latest-ddl')
 def test_submission_only_notification_uses_local_assignment_points_not_group_weight(self):
  from unittest.mock import patch
  from change_feed import notify_changes
  shared=self.root/'assistant_shared';shared.mkdir(exist_ok=True)
  (shared/'STUDY_INDEX.json').write_text(json.dumps({'items':[
   {'key':'course_1/assignments/2','scope':'course_1','kind':'assignments','assessment':{'points_possible':15,'group_weight':20}},
   {'key':'course_1/assignments/3','scope':'course_1','kind':'assignments','assessment':{'points_possible':0,'group_weight':100}}]}))
  graded={'id':'submission-graded','kind':'submissions','scope':'course_1','title':'作业2成绩更新','course':'DEMO1001','changed_fields':['score'],'before':{},'after':{'assignment_id':2,'score':12},
          'events':[{'id':'submission-graded','kind':'submissions','scope':'course_1','observed_at':'2035-03-24T03:00:00Z','changed_fields':['score'],'before':{},'after':{'assignment_id':2,'score':12}}]}
  zero={'id':'submission-zero','kind':'submissions','scope':'course_1','title':'作业3状态更新','course':'DEMO1001','changed_fields':['workflow_state'],'before':{},'after':{'assignment_id':3,'workflow_state':'submitted'},
        'events':[{'id':'submission-zero','kind':'submissions','scope':'course_1','observed_at':'2035-03-24T04:00:00Z','changed_fields':['workflow_state'],'before':{},'after':{'assignment_id':3,'workflow_state':'submitted'}}]}
  with patch('change_feed.feed',return_value=[zero,graded]),patch('change_feed.enqueue',return_value=True) as out:
   self.assertTrue(notify_changes(self.root,['run']))
  self.assertIn('最高优先',out.call_args.args[1]);self.assertIn('作业2成绩更新',out.call_args.args[2])
  self.assertEqual(out.call_args.args[3],'news?event=submission-graded')
 def test_html_never_becomes_ui_script(self):
  c=project('course_1','announcements','2','new',None,{'message':'<p>Due <b>Friday</b></p>'})
  self.assertEqual(c['text'],'Due Friday')
 def test_missing_reason_not_invented(self):self.assertEqual(project('course_1','files','2','first_missing_unknown',{'filename':'a'},None)['reason'],'unknown')
 def test_manual_goal_changes_visible_due(self):
  key=self.store.add_task({'title':'Reading'});target=time.time()+3600;self.store.edit_task(key,{'personal_due':target});self.assertEqual(next(t for t in self.store.tasks() if t['key']==key)['due_epoch'],target)
 def test_completion_not_submission(self):
  self.store.edit_task(self.item['key'],{'status':'done'});t=self.store.tasks()[0];self.assertEqual(t['canvas_submission'],'unsubmitted');self.assertEqual(t['status'],'done')
 def bridge(self):
  b=Bridge(self.store,'unused');b.rows=[];b.fail=False;b.calls=[]
  def call(mode,payload=None,**kwargs):
   b.calls.append(mode)
   if b.fail:return {'status':'read_timeout'}
   if mode=='apply':
    for t in payload['tasks']:
     b.rows=[r for r in b.rows if r['key']!=t['key']]+[dict(key=t['key'],id='native-1',completed=t['completed'],due_epoch=t['due_epoch'],alarms=t['alarm_epochs'])]
   return {'status':'ready','calendar_id':'managed','account':'iCloud','reminders':b.rows}
  b.call=call;authorize_fake_bridge(b);return b
 def test_multiple_alarm_readback_and_idempotence(self):
  self.store.edit_task(self.item['key'],{'personal_due':self.due})  # Explicit personal goal, independent of Canvas applicability.
  b=self.bridge();b.sync();self.assertEqual(len(b.rows[0]['alarms']),len(OFFSETS));b.calls=[];b.sync();self.assertNotIn('apply',b.calls)
 def test_native_completion_import(self):
  self.store.edit_task(self.item['key'],{'personal_due':self.due})  # Explicit personal goal, independent of Canvas applicability.
  b=self.bridge();b.sync();b.rows[0]['completed']=True;b.sync();self.assertEqual(self.store.tasks()[0]['status'],'done');self.assertEqual(self.store.tasks()[0]['canvas_submission'],'unsubmitted')
 def test_native_due_keeps_canvas_due(self):
  self.store.edit_task(self.item['key'],{'personal_due':self.due})  # Explicit personal goal, independent of Canvas applicability.
  b=self.bridge();b.sync();original=self.store.tasks()[0]['source_due'];planned=b.rows[0]['due_epoch'];b.rows[0]['due_epoch']+=86400;b.sync();t=self.store.tasks()[0];self.assertEqual(t['source_due'],original);self.assertEqual(t['due_epoch'],planned+86400)
 def test_native_removed_not_recreated(self):
  self.store.edit_task(self.item['key'],{'personal_due':self.due})  # Explicit personal goal, independent of Canvas applicability.
  b=self.bridge();b.sync();b.rows=[];b.calls=[];b.sync();self.assertTrue(self.store.tasks()[0]['native_missing']);self.assertNotIn('apply',b.calls)
 def test_failed_read_is_not_missing(self):
  b=self.bridge();b.sync();b.fail=True;b.sync();self.assertFalse(self.store.tasks()[0].get('native_missing',False))
 def test_ui_edit_wins_pending(self):
  self.store.edit_task(self.item['key'],{'personal_due':self.due})  # Explicit personal goal, independent of Canvas applicability.
  b=self.bridge();b.sync();self.store.edit_task(self.item['key'],{'status':'done'});b.sync();self.assertFalse(b.rows[0]['completed']);self.assertEqual(self.store.task_states()[self.item['key']]['status'],'done')  # Default saved policy excludes personal-complete items.
 def test_snooze_is_extra_alarm(self):
  self.store.edit_task(self.item['key'],{'personal_due':self.due})  # Explicit personal goal, independent of Canvas applicability.
  b=self.bridge();b.sync();self.store.edit_task(self.item['key'],{'snooze_until':time.time()+3600});b.sync();self.assertEqual(len(b.rows[0]['alarms']),len(OFFSETS)+1)
 def test_hidden_source_not_auto_reminder(self):
  self.item['course_state']='completed';self.write_index([self.item]);b=self.bridge();b.sync();self.assertEqual(b.rows,[])
 def test_undated_snooze_creates_alarm(self):
  key=self.store.add_task({'title':'Read announcement'});self.store.edit_task(key,{'snooze_until':time.time()+3600});b=self.bridge();b.sync();row=next(r for r in b.rows if r['key']==key);self.assertEqual(len(row['alarms']),1)
 def test_no_database_growth_from_unchanged_native_read(self):
  b=self.bridge();b.sync();b.sync()
  with self.store.db() as c:before=c.execute('select count(*) from events').fetchone()[0]
  b.sync()
  with self.store.db() as c:after=c.execute('select count(*) from events').fetchone()[0]
  self.assertEqual(before,after)
 def test_pending_review_is_submitted_for_personal_default(self):
  self.item['submission']['workflow_state']='pending_review';self.write_index([self.item]);self.assertEqual(self.store.tasks()[0]['status'],'done')
 def test_positive_optional_keeps_priority_and_personal_goal_alarms(self):
  self.item.update(title='Extra credit [Optional]',assessment={'points_possible':10,'grading_type':'not_graded','omit_from_final_grade':True})
  self.write_index([self.item])
  self.store.set_setting('content_priorities',{self.item['key']:'optional'})  # old saved override must not demote it
  task=self.store.tasks()[0]
  self.assertEqual(task['policy']['category'],'graded');self.assertEqual(task['policy']['level'],'high')
  self.assertEqual(task['policy']['reminder_strategy'],'multiple');self.assertTrue(task['policy']['action_is_optional'])
  self.assertFalse(task['native_enabled']);self.assertEqual(task['policy']['grade_status'],'points_excluded')
  self.store.edit_task(self.item['key'],{'personal_due':self.due,'native_enabled':True})
  b=self.bridge();b.sync();self.assertEqual(len(b.rows[0]['alarms']),len(OFFSETS))
  exported=self.store.export_tasks().read_text();self.assertIn('最高优先 · Canvas 有正分值',exported)
 def test_gpt_item_and_query_expose_score_and_priority(self):
  from study_portal import item_markdown,query_news
  from study_policy import classify
  item=dict(self.item,title='Extra credit [Optional]',assessment={'points_possible':10},published_at='2035-03-23T00:00:00Z',state='visible',last_seen='2035-03-23T00:00:00Z',freshness={'status':'ok','last_success':'2035-03-23T00:00:00Z'})
  item['policy']=classify(item);item['text_file']='items/test.md'
  text=item_markdown(item);self.assertIn('Canvas 原始分值：10',text);self.assertIn('最高优先',text)
  result=query_news({'generated_at':'2035-03-23T00:00:00Z','source_health':[],'items':[item],'changes_7d':[]},days=365)
  self.assertEqual(result['unverified_date_records'][0]['assessment']['points_possible'],10)
  self.assertEqual(result['unverified_date_records'][0]['policy']['category'],'graded')
 def test_manual_reminder_disable_is_preserved_after_reclassification(self):
  self.item.update(title='Extra credit [Optional]',assessment={'points_possible':10})
  self.write_index([self.item])
  self.store.edit_task(self.item['key'],{'native_enabled':False})
  self.assertFalse(self.store.tasks()[0]['native_enabled'])
 def test_unverified_canvas_date_cannot_schedule_reminder(self):
  from pathlib import Path
  task=self.store.tasks()[0];self.assertIn('适用性待核实',task['due_basis_label'])
  b=self.bridge();b.sync()
  self.assertEqual(b.rows,[])
  self.assertFalse(task['native_enabled']);self.assertEqual(task['reminder_plan'],[])
  app=(Path(__file__).resolve().parents[1]/'src/web/app.js').read_text()
  self.assertIn('Canvas 日期 · 待核实',app)
 def test_important_notice_followup_is_versioned_and_not_a_canvas_due(self):
  from study_policy import content_hash
  from study_briefs import atomic,cache_path
  notice={'key':'course_1/announcements/3','kind':'announcements','title':'Mandatory group registration','text':'Register your group.','course':'DEMO1001',
          'source':'https://canvas.example/announcements/3','state':'visible','course_state':'available','enrollments':[{'enrollment_state':'active'}],
          'source_confirmation':{'status':'current','confirmed_in_generation':True},'actionability_status':'actionable',
          'published_at':time.strftime('%Y-%m-%dT%H:%M:%S+00:00',time.gmtime(time.time()-3600))}
  def cache():atomic(cache_path(self.root,notice),{'status':'ready','source_hash':content_hash(notice),'title_zh':'必须登记小组','summary_zh':'请登记小组',
      'importance':'important','evidence_quotes':['Register your group.'],'steps':[{'text':'登记小组','basis':'原文要求','source':notice['source']}],
      'generated_at':time.strftime('%Y-%m-%dT%H:%M:%S+00:00',time.gmtime())})
  cache();self.write_index([notice])
  task=self.store.tasks()[0];self.assertEqual(task['kind'],'notice_followup');self.assertIsNone(task['source_due']);self.assertTrue(task['native_enabled']);self.assertIn('系统建议',task['due_basis_label'])
  self.store.edit_task(task['key'],{'status':'done'});self.assertEqual(self.store.tasks()[0]['status'],'done')
  notice['text']='Register your group. Updated instructions.';cache();self.write_index([notice])
  task=self.store.tasks()[0];self.assertEqual(task['status'],'todo');self.assertTrue(task['source_updated_since_review'])
 def test_brief_failure_state_is_visible_without_hiding_cached_summary(self):
  from study_policy import content_hash
  from study_briefs import atomic,cache_path
  notice={'key':'course_1/announcements/3','kind':'announcements','title':'Mandatory registration','text':'Register now.','course':'DEMO1001'}
  self.write_index([notice])
  h=content_hash(notice);atomic(cache_path(self.root,notice),{'status':'needs_full','source_hash':h,'title_zh':'登记','summary_zh':'请登记'})
  atomic(self.root/'content_briefs/retries.json',{h:{'attempts':3,'reason':'incomplete_translation'}})
  row=Workbench(self.root,self.root,'missing').overview()['announcements'][0]
  self.assertEqual(row['brief']['summary_zh'],'请登记');self.assertEqual(row['brief_retry']['status'],'retry_wait')
  atomic(self.root/'content_briefs/retries.json',{h:{'attempts':3,'exhausted':True,'reason':'incomplete_translation'}})
  row=Workbench(self.root,self.root,'missing').overview()['announcements'][0]
  self.assertEqual(row['brief_retry']['status'],'manual_retry_required')
 def test_old_announcement_offers_on_demand_translation(self):
  notice={'key':'course_1/announcements/3','kind':'announcements','title':'Old notice','text':'Read this.','course':'DEMO1001','published_at':'2024-01-01T00:00:00Z'}
  self.write_index([notice])
  row=Workbench(self.root,self.root,'missing').overview()['announcements'][0]
  self.assertEqual(row['brief_retry']['status'],'archived')
 def test_full_brief_change_invalidates_publication_digest(self):
  shared=self.root/'assistant_shared';detail=shared/'briefs/example.md';detail.parent.mkdir()
  (shared/'STUDY_BRIEFS.md').write_text('same index')
  detail.write_text('first full translation')
  wb=Workbench(self.root,self.root,'missing');before=wb.briefs_digest()
  detail.write_text('second full translation')
  self.assertNotEqual(wb.briefs_digest(),before)
 def test_recording_permission_wait_does_not_block_tasks(self):
  wb=Workbench(self.root,self.root,'missing');waiting=threading.Event();release=threading.Event()
  def blocked():waiting.set();release.wait(3);return []
  wb.library.catalog=blocked
  try:
   start=time.monotonic();state=wb.overview()
   self.assertLess(time.monotonic()-start,1);self.assertTrue(state['tasks']);self.assertEqual(state['lecture_state'],'loading');self.assertTrue(waiting.wait(1))
  finally:release.set();wb.catalog_thread.join(3)
 def test_failed_catalog_retains_previous_rows(self):
  wb=Workbench(self.root,self.root,'missing');wb.catalog_snapshot['rows']=[{'id':'previous'}]
  def denied():raise PermissionError()
  wb.library.catalog=denied;wb.scan_recordings()
  state=wb.overview();self.assertEqual(state['lectures'],[{'id':'previous'}]);self.assertEqual(state['lecture_state'],'failed');self.assertIn('macOS',state['lecture_error'])
class Classroom(unittest.TestCase):
 def test_source_replacement_invalidates_completed_transcript(self):
  from classroom_library import Library,sha
  with tempfile.TemporaryDirectory() as temp:
   r=Path(temp);raw=r/'DEMO1003/01_原始录音';raw.mkdir(parents=True);src=raw/'Class.m4a';src.write_bytes(b'original-audio');h=sha(src)
   out=r/'DEMO1003/02_转写'/('Class_'+h[:8]);run=out/'run_test';run.mkdir(parents=True)
   (run/'Class.json').write_text(json.dumps({'duration':10,'segments':[{'start':0,'end':10,'text':'Test'}]}));(run/'Class.srt').write_text('srt')
   (out/'完成.json').write_text(json.dumps({'source_sha256':h,'srt_files':['run_test/Class.srt'],'audio_duration_seconds':10}))
   store=Store(r/'data');lib=Library(r/'data',r,store);self.assertEqual(lib.catalog()[0]['status'],'transcribed')
   oldid=lib.catalog()[0]['id'];renamed=raw/'Renamed.m4a';src.rename(renamed);row=lib.catalog()[0];self.assertEqual(row['id'],oldid);self.assertEqual(row['status'],'transcribed');self.assertEqual(len(lib.segments(row)),1)
   renamed.write_bytes(b'different audio');self.assertEqual(lib.catalog()[0]['status'],'new')
 def test_user_pause_stays_paused(self):
  from classroom_library import Library,sha
  with tempfile.TemporaryDirectory() as temp:
   r=Path(temp);raw=r/'DEMO1003/01_原始录音';raw.mkdir(parents=True);src=raw/'Class.m4a';src.write_bytes(b'audio');out=r/'DEMO1003/02_转写'/('Class_'+sha(src)[:8]);run=out/'run_test';run.mkdir(parents=True);(out/'暂停.json').write_text('{}');(run/'进度.json').write_text('{"completed_chunks":3,"total_chunks":11}')
   row=Library(r/'data',r,Store(r/'data')).catalog()[0];self.assertEqual(row['status'],'paused');self.assertEqual(row['completed_chunks'],3)
class HTTP(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.wb=Workbench(self.tmp.name,self.tmp.name,'missing');self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.server.wb=self.wb;self.port=self.server.server_port;threading.Thread(target=self.server.serve_forever,daemon=True).start()
 def tearDown(self):self.server.shutdown();self.server.server_close();self.tmp.cleanup()
 def request(self,path,headers={},body=None):
  req=urllib.request.Request('http://127.0.0.1:'+str(self.port)+path,data=json.dumps(body).encode() if body else None,headers=headers)
  # CI and developer Macs may set a system HTTP proxy. These tests must talk
  # directly to their own ephemeral loopback server, with a bounded timeout.
  opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
  try:r=opener.open(req,timeout=5);return r.status,json.loads(r.read())
  except urllib.error.HTTPError as e:return e.code,json.loads(e.read())
 def test_other_site_cannot_mutate(self):self.assertEqual(self.request('/api/action',{'Origin':'https://bad.example','X-Canvas-Study-Token':self.wb.token},{'action':'add_task','title':'bad'})[0],403)
 def test_rebinding_host_denied(self):self.assertEqual(self.request('/api/state',{'Host':'bad.example'})[0],403)
 def test_valid_ui_can_save(self):
  status,v=self.request('/api/action',{'Origin':'http://127.0.0.1:'+str(self.port),'X-Canvas-Study-Token':self.wb.token},{'action':'add_task','title':'Test'})
  self.assertEqual(status,200);self.assertTrue(v['key'].startswith('manual/'))
 def test_positive_points_cannot_be_demoted_by_manual_override(self):
  item={'key':'course_1/assignments/2','kind':'assignments','title':'Optional assignment','assessment':{'points_possible':10}}
  shared=self.wb.root/'assistant_shared';shared.mkdir(exist_ok=True);(shared/'STUDY_INDEX.json').write_text(json.dumps({'items':[item]}))
  status,value=self.request('/api/action',{'Origin':'http://127.0.0.1:'+str(self.port),'X-Canvas-Study-Token':self.wb.token},{'action':'priority','key':item['key'],'value':'optional'})
  self.assertEqual(status,400);self.assertIn('正分值',value['error'])
 def test_arbitrary_file_not_served(self):self.assertEqual(self.request('/file?key=/etc/passwd')[0],400)
if __name__=='__main__':unittest.main(verbosity=2)
