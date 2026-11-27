import unittest,datetime,sys,json,sqlite3,tempfile,types,time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'src'))
from study_policy import classify,content_hash
from study_briefs import prepare,validate,select_provider,call_provider,system_proxy_env,parse_model_json,ModelOutputError,automatic_target,Worker,brief,enrich,cache_path,atomic,progress,load,translation_segments,segment_cache_path,system_for_payload,normalize_retry_for_item

class Policy(unittest.TestCase):
    def item(self,**kw):return dict({'key':'course_1/assignments/2','kind':'assignments','title':'Assignment','text':'Submit your work.','assessment':{'points_possible':100,'grading_type':'points','omit_from_final_grade':False}},**kw)
    def test_points_not_course_percentage(self):
        p=classify(self.item());self.assertEqual(p['category'],'graded');self.assertIn('总评占比',''.join(p['evidence']))
    def test_ungraded_submission_still_important(self):
        p=classify(self.item(title='Interview Submission [non-mark bearing]',assessment={'points_possible':0,'grading_type':'points'}));self.assertEqual(p['category'],'important');self.assertEqual(p['grade_status'],'not_counted')
    def test_positive_points_with_nongraded_text_is_high_and_conflicted(self):
        p=classify(self.item(title='Interview Submission [non-mark bearing]'));self.assertEqual(p['category'],'graded');self.assertEqual(p['grade_status'],'grading_conflict')
    def test_optional_document_not_required(self):
        p=classify(self.item(title='Additional Document [Optional]',assessment={'points_possible':0,'grading_type':'points'}));self.assertEqual(p['category'],'optional');self.assertFalse(p['requires_action'])
    def test_optional_graded_is_highest_with_default_alarm(self):
        p=classify(self.item(title='Extra Credit [Optional]'));self.assertEqual(p['category'],'graded');self.assertFalse(p['requires_action']);self.assertEqual(p['reminder_strategy'],'multiple')
    def test_any_positive_canvas_points_remain_high_even_when_grade_settings_exclude_it(self):
        variants=[{'points_possible':10,'grading_type':None},
                  {'points_possible':10,'grading_type':'not_graded'},
                  {'points_possible':10,'grading_type':'points','omit_from_final_grade':True},
                  {'points_possible':10,'grading_type':'points','weighted_groups':True,'group_weight':0}]
        for assessment in variants:
            with self.subTest(assessment=assessment):
                p=classify(self.item(title='Optional exercise',assessment=assessment))
                self.assertEqual((p['category'],p['level'],p['translation_mode'],p['reminder_strategy']),('graded','high','full','multiple'))
                self.assertTrue(p['action_is_optional'])
        self.assertEqual(classify(self.item(title='Optional exercise',assessment={'points_possible':0}))['category'],'optional')
    def test_buried_optional_word_does_not_downgrade(self):
        p=classify(self.item(text='Submit the assignment. Optional bonus example may be attached.'));self.assertEqual(p['category'],'graded')
    def test_hash_does_not_change_for_polling(self):
        i=self.item();h=content_hash(i);i['last_seen']='new';self.assertEqual(h,content_hash(i));i['text']+=' New requirement';self.assertNotEqual(h,content_hash(i))
    def test_every_paragraph_must_be_translated(self):
        i=self.item(text='First paragraph.\n\nSecond paragraph.');p=prepare(i)
        with self.assertRaisesRegex(ValueError,'incomplete_translation'):validate({'key':i['key'],'title_zh':'作业','summary_zh':'提交','translated_paragraphs':[{'id':'0','zh':'第一段'}]},i,p)
    def test_unfounded_required_step_dropped(self):
        i=self.item();p=prepare(i);r={'key':i['key'],'title_zh':'作业','summary_zh':'提交','steps':[{'text':'Pay a fee','quote':'pay $500','basis':'source'}],'translated_paragraphs':[{'id':'0','zh':'提交作业'}]}
        self.assertEqual(validate(r,i,p)['steps'],[])
    def test_one_word_per_long_paragraph_is_not_full_translation(self):
        i=self.item(text='Complete and submit the required written report with all sections and references. '*12)
        p=prepare(i);r={'key':i['key'],'title_zh':'报告','summary_zh':'提交报告','translated_paragraphs':[{'id':'0','zh':'报告'}]}
        with self.assertRaisesRegex(ValueError,'translation_too_short'):validate(r,i,p)
    def test_malformed_one_item_does_not_crash_batch_validator(self):
        i=self.item();p=prepare(i)
        with self.assertRaisesRegex(ValueError,'invalid_translation_shape'):validate({'key':i['key'],'title_zh':'作业','summary_zh':'提交','translated_paragraphs':['bad']},i,p)
    def test_optional_model_evidence_may_be_null_without_losing_valid_translation(self):
        i=self.item();p=prepare(i)
        result=validate({'key':i['key'],'title_zh':'作业','summary_zh':'提交作业','importance':'important',
                         'translated_paragraphs':[{'id':'0','zh':'提交你的作业。'}],
                         'evidence_quotes':None,'steps':None},i,p)
        self.assertEqual(result['summary_zh'],'提交作业')
        self.assertEqual(result['evidence_quotes'],[])
    def test_expiry_never_uses_unconfigured_fallback(self):
        config={'providers':[{'id':'provider_alpha','enabled':True,'consented':True,'stop_at':'2035-01-01T00:00:00+08:00'},{'id':'openai','enabled':False,'consented':False}]}
        self.assertIsNone(select_provider(config,datetime.datetime.fromisoformat('2035-01-01T00:00:01+08:00')))
    def test_consented_codex_fallback_after_expiry_or_provider_circuit(self):
        config={'providers':[{'id':'provider_alpha','enabled':True,'consented':True,'stop_at':'2035-01-01T00:00:00+08:00'},
                             {'id':'provider_beta','enabled':True,'consented':True,'adapter':'codex_exec'}]}
        self.assertEqual(select_provider(config,datetime.datetime.fromisoformat('2035-01-01T00:00:01+08:00'))['id'],'provider_beta')
        self.assertEqual(select_provider(config,datetime.datetime.fromisoformat('2034-12-30T00:00:00+08:00'),{'provider_alpha'})['id'],'provider_beta')
    def test_codex_cli_receives_course_text_on_stdin_with_tools_disabled(self):
        payload={'items':[{'title':'Exam on Friday'}]}
        answer={'items':[{'title_zh':'周五考试'}]}
        events='\n'.join((json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(answer)}}),
                          json.dumps({'type':'turn.completed','usage':{'input_tokens':12000,'output_tokens':100}})))
        seen={}
        def fake_run(cmd,**kwargs):
            seen.update(cmd=cmd,**kwargs)
            return types.SimpleNamespace(returncode=0,stdout=events,stderr='')
        with patch('study_briefs.CODEX_BINARY',new=types.SimpleNamespace(is_file=lambda:True)), patch('study_briefs.subprocess.run',side_effect=fake_run):
            result,usage=call_provider({'adapter':'codex_exec','model':'gpt-6-luna'},payload,None)
        self.assertEqual(result,answer)
        self.assertEqual(usage['input_tokens'],12000)
        self.assertIn('--ephemeral',seen['cmd']);self.assertIn('read-only',seen['cmd'])
        self.assertIn('shell_tool',seen['cmd']);self.assertIn('plugins',seen['cmd'])
        self.assertIn('Exam on Friday',seen['input'])
        self.assertNotIn('Exam on Friday',' '.join(seen['cmd']))
        self.assertNotIn('OPENAI_API_KEY',seen['env'])
    def test_codex_tool_event_is_rejected_even_with_valid_answer(self):
        events='\n'.join((json.dumps({'type':'item.started','item':{'type':'command_execution','command':'ls'}}),
                          json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'{"items":[]}'}}),
                          json.dumps({'type':'turn.completed','usage':{}})))
        with patch('study_briefs.CODEX_BINARY',new=types.SimpleNamespace(is_file=lambda:True)), patch('study_briefs.subprocess.run',return_value=types.SimpleNamespace(returncode=0,stdout=events,stderr='')):
            with self.assertRaisesRegex(ValueError,'codex_tool_call_blocked'):
                call_provider({'adapter':'codex_exec','model':'gpt-6-luna'}, {'items':[]},None)
    def test_mac_system_proxy_is_forwarded_without_changing_global_settings(self):
        sample='''<dictionary> {
  HTTPEnable : 1
  HTTPPort : 3128
  HTTPProxy : 127.0.0.1
  HTTPSEnable : 1
  HTTPSPort : 3128
  HTTPSProxy : 127.0.0.1
}'''
        with patch('study_briefs.subprocess.run',return_value=types.SimpleNamespace(returncode=0,stdout=sample)):
            env=system_proxy_env()
        self.assertEqual(env['HTTPS_PROXY'],'http://127.0.0.1:3128')
        self.assertEqual(env['HTTP_PROXY'],'http://127.0.0.1:3128')
    def test_provider_preface_is_tolerated_but_truncated_json_keeps_usage(self):
        self.assertEqual(parse_model_json('结果如下： {"items": []} 已完成',{'total_tokens':10}),{'items':[]})
        with self.assertRaises(ModelOutputError) as failure:
            parse_model_json('{"items": [',{'total_tokens':123})
        self.assertEqual(failure.exception.usage['total_tokens'],123)
    def test_old_announcement_is_archived_but_assignments_stay_eligible(self):
        old={'kind':'announcements','published_at':'2024-10-01T00:00:00Z'}
        at=datetime.datetime.fromisoformat('2034-12-30T00:00:00+00:00')
        self.assertFalse(automatic_target(old,at))
        self.assertTrue(automatic_target(dict(old,kind='assignments'),at))
        self.assertTrue(automatic_target(dict(old,due_at='2035-01-05T00:00:00Z'),at))
    def test_positive_points_cannot_be_downgraded_by_model_or_user(self):
        with tempfile.TemporaryDirectory() as root:
            item=self.item(kind='announcements',title='Optional graded activity')
            atomic(cache_path(root,item),{'status':'ready','source_hash':content_hash(item),'importance':'optional','evidence_quotes':['Optional graded activity'],'summary_zh':'可选活动'})
            result=enrich(root,item,override='optional')
            self.assertEqual(result['policy']['category'],'graded')
            self.assertEqual(result['policy']['level'],'high')
            self.assertEqual(result['policy']['translation_mode'],'full')
            self.assertEqual(result['policy']['reminder_strategy'],'multiple')
            self.assertIn('override_blocked',result['policy'])
    def test_manual_elevation_requests_full_translation_and_multiple_reminders(self):
        with tempfile.TemporaryDirectory() as root:
            item=self.item(kind='announcements',title='Reference material',assessment={})
            policy=enrich(root,item,override='important')['policy']
            self.assertEqual((policy['translation_mode'],policy['reminder_strategy'],policy['level']),('full','multiple','high'))
    def test_model_cannot_lower_rule_based_high_importance(self):
        with tempfile.TemporaryDirectory() as root:
            item=self.item(kind='announcements',title='Mandatory group change',assessment={})
            atomic(cache_path(root,item),{'status':'ready','source_hash':content_hash(item),'importance':'optional',
                'evidence_quotes':['Mandatory group change'],'summary_zh':'变更'})
            policy=enrich(root,item)['policy']
            self.assertEqual(policy['level'],'high')
            self.assertEqual(policy['reminder_strategy'],'multiple')

class WorkerReliability(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.config=self.root/'config.json'
        atomic(self.config,{'enabled':True,'providers':[{'id':'test','enabled':True,'consented':True,
            'base_url':'https://api.example.org/v1','model':'test','keychain_service':'test',
            'max_items_per_day':40,'max_calls_per_day':20}]})
        (self.root/'assistant_shared').mkdir()
        with sqlite3.connect(self.root/'workbench.sqlite3') as c:c.execute('create table settings(key text,body text)')
        self.worker=Worker(self.root,self.config)
    def item(self,n,kind='assignments'):
        return {'key':'course_1/'+kind+'/'+str(n),'kind':kind,'title':'Assignment '+str(n),
                'text':'Submit your work.','course':'DEMO1004','source':'https://canvas.example/'+str(n),
                'assessment':{'points_possible':10,'grading_type':'points'}}
    def index(self,*items):atomic(self.root/'assistant_shared/STUDY_INDEX.json',{'items':list(items)})
    def offline(self,answer):
        return patch.dict(sys.modules,{'power_state':types.SimpleNamespace(lid_state=lambda:'open'),
                                       'keychain_setup':types.SimpleNamespace(read=lambda service:'test-key')})
    def dual_provider_config(self,expired_primary=False):
        config=json.loads(self.config.read_text())
        joy=dict(config['providers'][0],id='provider_alpha',adapter='chat_completions',model='test',keychain_service='joy',
                 min_seconds_between_calls=0,max_items_per_day=100,max_calls_per_day=50,max_total_tokens_per_day=900000)
        if expired_primary:joy['stop_at']='2020-01-01T00:00:00+08:00'
        codex={'id':'provider_beta','adapter':'codex_exec','enabled':True,'consented':True,'model':'gpt-6-luna',
               'min_seconds_between_calls':0,'max_items_per_day':100,'max_calls_per_day':50,
               'max_output_tokens_per_call':9000,'fixed_input_tokens_per_call':16000,'max_total_tokens_per_day':900000}
        config['providers']=[joy,codex];atomic(self.config,config)
    def valid_answer(self,item):
        return {'items':[{'key':item['key'],'title_zh':'作业','summary_zh':'请提交作业。','importance':'important',
                          'translated_paragraphs':[{'id':'0','zh':'请提交作业。'}]}]}
    def test_malformed_response_item_does_not_poison_valid_item(self):
        a,b=self.item(1),self.item(2);self.index(a,b)
        response={'items':[{'key':a['key'],'title_zh':'作业一','summary_zh':'提交作业','importance':'important',
                            'translated_paragraphs':[{'id':'0','zh':'提交你的作业。'}]},
                           {'key':[],'title_zh':'坏条目'}]}
        with self.offline(response),patch('study_briefs.call_provider',return_value=(response,{})):
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(brief(self.root,a)['status'],'ready')
        self.assertIsNone(brief(self.root,b))
        self.assertEqual(self.worker.status()['status'],'partial')
        self.assertEqual(self.worker.failure_state(b['key'])['attempts'],1)
        exported=json.loads((self.root/'BRIEFS_EXPORT.json').read_text())
        self.assertEqual((exported['completed'],exported['total']),(1,2))
    def test_needs_full_summary_survives_failed_completion_and_manual_retry(self):
        item=self.item(3,kind='announcements');self.index(item)
        atomic(cache_path(self.root,item),{'status':'needs_full','source_hash':content_hash(item),
            'summary_zh':'保留的中文摘要','title_zh':'作业公告','importance':'important','evidence_quotes':['Submit your work.'],
            'steps':[],'provider':'test','model':'test','mode':'summary'})
        with self.offline(None),patch('study_briefs.call_provider',return_value=({'items':[]},{})):
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(brief(self.root,item)['summary_zh'],'保留的中文摘要')
        self.assertEqual(self.worker.failure_state(item['key'])['attempts'],1)
        atomic(self.root/'content_briefs/retries.json',{content_hash(item):{'attempts':3,'reason':'incomplete_translation','retry_after':time.time()+3600}})
        self.assertEqual(self.worker.failure_state(item['key'])['status'],'manual_retry_required')
        self.assertEqual(self.worker.retry_failed(item['key'])['status'],'queued_for_retry')
        self.assertEqual(self.worker.failure_state(item['key'])['status'],'none')
        self.assertEqual(brief(self.root,item)['summary_zh'],'保留的中文摘要')
    def test_cost_cap_counts_attempts_and_ignores_unrelated_files(self):
        item=self.item(4);other={'key':'file/1','kind':'files','title':'Slide','text':'Reference'};self.index(item,other)
        config=json.loads(self.config.read_text());config['providers'][0]['max_calls_per_day']=1;atomic(self.config,config)
        attempts=self.root/'content_briefs/attempts.jsonl'
        attempts.write_text(json.dumps({'date':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat(),'provider':'test','items':1})+'\n')
        with self.offline(None),patch('study_briefs.call_provider') as call:
            self.assertFalse(self.worker.run_batch());call.assert_not_called()
        self.assertEqual(self.worker.status()['status'],'daily_limit')
        self.assertEqual(progress(self.root,[item,other])['total'],1)
    def test_codex_batch_uses_saved_oauth_without_reading_app_keychain(self):
        item=self.item(8);self.index(item)
        config=json.loads(self.config.read_text());config['providers'][0].update(id='provider_beta',adapter='codex_exec',model='gpt-6-luna')
        atomic(self.config,config)
        response={'items':[{'key':item['key'],'title_zh':'作业','summary_zh':'提交作业','importance':'important',
                            'translated_paragraphs':[{'id':'0','zh':'提交你的作业。'}]}]}
        with patch.dict(sys.modules,{'power_state':types.SimpleNamespace(lid_state=lambda:'open'),
                                     'keychain_setup':types.SimpleNamespace(read=lambda service:(_ for _ in ()).throw(AssertionError('keychain read')))}),\
             patch('study_briefs.call_provider',return_value=(response,{'input_tokens':12000,'output_tokens':100})):
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(brief(self.root,item)['provider'],'provider_beta')
    def test_legacy_three_failures_route_to_codex_after_primary_expiry(self):
        item=self.item(18);self.index(item);self.dual_provider_config(expired_primary=True)
        atomic(self.root/'content_briefs/retries.json',{content_hash(item):{'attempts':3,'reason':'translation_too_short','retry_after':time.time()+3600}})
        calls=[]
        def fake_call(provider,payload,key):
            calls.append(provider['id']);return self.valid_answer(item),{}
        with self.offline(None),patch('study_briefs.call_provider',side_effect=fake_call):
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(calls,['provider_beta'])
        self.assertEqual(brief(self.root,item)['provider'],'provider_beta')
    def test_quality_failures_are_retried_one_item_per_fallback_call(self):
        first,second=self.item(22),self.item(23);self.index(first,second);self.dual_provider_config()
        atomic(self.root/'content_briefs/retries.json',{
            content_hash(item):{'attempts':3,'reason':'translation_too_short','retry_after':0}
            for item in (first,second)})
        seen=[]
        def fake_call(provider,payload,key):
            keys=[row['key'] for row in payload['items']];seen.append(keys)
            item=first if keys==[first['key']] else second
            return self.valid_answer(item),{}
        with self.offline(None),patch('study_briefs.call_provider',side_effect=fake_call):
            self.assertTrue(self.worker.run_batch())
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(sorted(seen),[[first['key']],[second['key']]])
    def test_three_validation_failures_per_provider_stop_without_cycling(self):
        item=self.item(19);self.index(item);self.dual_provider_config();calls=[]
        def invalid_call(provider,payload,key):
            calls.append(provider['id']);return {'items':[]},{}
        with self.offline(None),patch('study_briefs.call_provider',side_effect=invalid_call):
            for index in range(6):
                self.assertTrue(self.worker.run_batch())
                failures=load(self.root/'content_briefs/retries.json');row=failures[content_hash(item)]
                if index==2:
                    self.assertEqual(self.worker.failure_state(item['key'])['status'],'retry_wait')
                    self.assertEqual(row['attempts'],0)  # Codex is now the next routed provider.
                row['retry_after']=0;atomic(self.root/'content_briefs/retries.json',failures)
            self.assertFalse(self.worker.run_batch())
        self.assertEqual(calls,['provider_alpha']*3+['provider_beta']*3)
        failure=self.worker.failure_state(item['key'])
        self.assertEqual(failure['status'],'manual_retry_required')
        self.assertEqual(failure['attempts_by_provider'],{'provider_alpha':3,'provider_beta':3})
    def test_missing_provider_alpha_keychain_circuits_to_consented_codex(self):
        item=self.item(20);self.index(item);self.dual_provider_config();calls=[]
        fake_modules={'power_state':types.SimpleNamespace(lid_state=lambda:'open'),
                      'keychain_setup':types.SimpleNamespace(read=lambda service:None)}
        def fake_call(provider,payload,key):
            calls.append(provider['id']);return self.valid_answer(item),{}
        with patch.dict(sys.modules,fake_modules),patch('study_briefs.call_provider',side_effect=fake_call):
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(calls,['provider_beta'])
        self.assertEqual(load(self.root/'BRIEFS_PROVIDER_STATE.json')['provider_alpha']['reason'],'credential_required')
        attempts=[json.loads(line) for line in (self.root/'content_briefs/attempts.jsonl').read_text().splitlines()]
        self.assertEqual([row['provider'] for row in attempts],['provider_beta'])
    def test_provider_quota_failure_does_not_exhaust_content_attempts(self):
        item=self.item(21);self.index(item);self.dual_provider_config(expired_primary=True)
        with self.offline(None),patch('study_briefs.call_provider',side_effect=ValueError('codex_quota_exhausted')):
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(load(self.root/'content_briefs/retries.json'),{})
        self.assertEqual(load(self.root/'BRIEFS_PROVIDER_STATE.json')['provider_beta']['reason'],'codex_quota_exhausted')
    def test_token_budget_prevents_a_paid_call_before_it_starts(self):
        item=self.item(6);self.index(item)
        config=json.loads(self.config.read_text());config['providers'][0]['max_total_tokens_per_day']=1000;atomic(self.config,config)
        with self.offline(None),patch('study_briefs.call_provider') as call:
            self.assertFalse(self.worker.run_batch());call.assert_not_called()
        self.assertEqual(self.worker.status()['status'],'daily_limit')
        self.assertIn('token',self.worker.status()['reason'])
    def test_completed_items_are_ready_even_after_daily_cap(self):
        item=self.item(5);self.index(item)
        atomic(cache_path(self.root,item),{'status':'ready','source_hash':content_hash(item),'summary_zh':'已完成'})
        config=json.loads(self.config.read_text());config['providers'][0]['max_calls_per_day']=1;atomic(self.config,config)
        (self.root/'content_briefs/attempts.jsonl').write_text(json.dumps({'date':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat(),'provider':'test','items':1})+'\n')
        with self.offline(None):self.assertFalse(self.worker.run_batch())
        self.assertEqual(self.worker.status()['status'],'ready')
    def test_manual_retry_still_counts_new_failure(self):
        item=self.item(6);self.index(item)
        atomic(self.root/'content_briefs/retries.json',{content_hash(item):{'attempts':3,'reason':'missing_result','retry_after':time.time()+3600}})
        self.assertEqual(self.worker.retry_failed(item['key'])['status'],'queued_for_retry')
        with self.offline(None),patch('study_briefs.call_provider',return_value=({'items':[]},{})):
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(self.worker.failure_state(item['key'])['attempts'],1)
    def test_validation_retry_isolated_from_other_items(self):
        a,b=self.item(10),self.item(11);self.index(a,b)
        atomic(self.root/'content_briefs/retries.json',{content_hash(a):{'attempts':1,'reason':'translation_too_short','retry_after':time.time()-1}})
        seen=[]
        def fake_call(provider,payload,key):
            seen.append([x['key'] for x in payload['items']])
            return {'items':[{'key':a['key'],'title_zh':'作业','summary_zh':'提交作业','importance':'important',
                              'translated_paragraphs':[{'id':'0','zh':'提交你的作业。'}]}]},{}
        with self.offline(None),patch('study_briefs.call_provider',side_effect=fake_call):
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(seen,[[a['key']]])
        self.assertEqual(brief(self.root,a)['status'],'ready')
    def test_malformed_model_output_is_charged_to_daily_token_budget(self):
        item=self.item(12);self.index(item)
        with self.offline(None),patch('study_briefs.call_provider',side_effect=ModelOutputError({'total_tokens':4321})):
            self.assertTrue(self.worker.run_batch())
        usage=[json.loads(line) for line in (self.root/'content_briefs/usage.jsonl').read_text().splitlines()]
        self.assertEqual(usage[-1]['usage']['total_tokens'],4321)
        self.assertEqual(usage[-1]['outcome'],'invalid_provider_json')
        self.assertEqual(self.worker.failure_state(item['key'])['reason'],'invalid_provider_json')
    def test_malformed_batch_has_actionable_safe_status(self):
        item=self.item(121);self.index(item)
        with self.offline(None),patch('study_briefs.call_provider',return_value=({'unexpected':[]},{})):
            self.assertTrue(self.worker.run_batch())
        self.assertEqual(self.worker.failure_state(item['key'])['reason'],'invalid_batch_shape')
        self.assertIn('模型回复缺少完整的事项列表',self.worker.status()['reason'])
    def test_archived_announcement_can_be_requested_once_without_background_backlog(self):
        old=self.item(13,kind='announcements');old['published_at']='2024-10-01T00:00:00Z';self.index(old)
        with self.offline(None),patch('study_briefs.call_provider') as call:
            self.assertFalse(self.worker.run_batch());call.assert_not_called()
        self.assertEqual(self.worker.status()['archived'],1)
        self.assertEqual(self.worker.failure_state(old['key'])['status'],'archived')
        self.assertEqual(self.worker.retry_failed(old['key'])['status'],'queued_for_retry')
        response={'items':[{'key':old['key'],'title_zh':'作业','summary_zh':'提交作业','importance':'important',
                            'translated_paragraphs':[{'id':'0','zh':'提交你的作业。'}]}]}
        with self.offline(None),patch('study_briefs.call_provider',return_value=(response,{})) as call:
            self.assertTrue(self.worker.run_batch());self.assertEqual(call.call_count,1)
        self.assertEqual(brief(self.root,old)['status'],'ready')
        self.assertEqual(load(self.root/'content_briefs/manual_requests.json',[]),[])

    def test_archived_ready_summary_can_be_requested_once_as_full_translation(self):
        old=self.item(14,kind='announcements')
        old.update(title='Library opening hours',text='The library is open from 9:00 to 17:00 on weekdays.\n\nPlease contact the help desk for questions.',
                   assessment={},published_at='2024-10-01T00:00:00Z')
        self.index(old)
        self.assertEqual(classify(old)['translation_mode'],'summary')
        atomic(cache_path(self.root,old),{'status':'ready','source_hash':content_hash(old),'summary_zh':'图书馆开放时间摘要',
            'title_zh':'图书馆开放时间','importance':'routine','evidence_quotes':[],'mode':'summary'})

        self.assertEqual(self.worker.failure_state(old['key'])['status'],'archived')
        self.assertEqual(self.worker.retry_failed(old['key'])['status'],'queued_for_retry')
        response={'items':[{'key':old['key'],'title_zh':'图书馆开放时间','summary_zh':'工作日开放。',
                            'importance':'routine','translated_paragraphs':[
                                {'id':'0','zh':'图书馆在工作日的开放时间为上午九点至下午五点。'},
                                {'id':'1','zh':'如有问题，请联系服务台。'}]}]}
        with self.offline(None),patch('study_briefs.call_provider',return_value=(response,{})) as call:
            self.assertTrue(self.worker.run_batch())
            self.assertEqual(call.call_count,1)
            sent=call.call_args.args[1]['items'][0]
            self.assertEqual(sent['mode'],'full')
            self.assertEqual([p['id'] for p in sent['paragraphs']],['0','1'])
            saved=brief(self.root,old)
            self.assertEqual((saved['status'],saved['mode']),('ready','full'))
            self.assertIn('下午五点',saved['translated_text'])
            self.assertEqual(load(self.root/'content_briefs/manual_requests.json',[]),[])
            self.assertFalse(self.worker.run_batch())
            self.assertEqual(call.call_count,1)

    def test_translation_segments_are_bounded_complete_and_keep_source_links(self):
        paragraphs=['Paragraph %02d. '%n+('Detailed English source sentence with enough text. '*14) for n in range(35)]
        paragraphs[5]+=' See https://canvas.example/resource?id=5 for details.'
        item=self.item(31,kind='announcements');item.update(title='Mandatory course announcement',text='\n\n'.join(paragraphs),assessment={})
        segments=translation_segments(item)
        flattened=[unit for segment in segments for unit in segment]
        self.assertGreater(len(segments),1)
        self.assertEqual([unit['id'] for unit in flattened],[str(n) for n in range(35)])
        self.assertTrue(all(len(segment)<=10 and sum(len(unit['text']) for unit in segment)<=5200 for segment in segments))
        self.assertIn('https://canvas.example/resource?id=5',flattened[5]['text'])
        state={'metadata':{'summary_zh':'已缓存摘要'}}
        request=__import__('study_briefs').prepare_segment(item,1,state)
        self.assertEqual(request['task'],'segment_translation')
        self.assertLess(len(request['text']),len(item['text']))
        prompt=system_for_payload({'items':[request]})
        self.assertIn('paragraphs',prompt)
        self.assertIn('最外层 {"items":[...]}',prompt)

    def test_exhausted_long_notice_is_migrated_and_resumes_segmented_automatically(self):
        paragraphs=['Notice paragraph %02d. '%n + ('The class requires students to review the full instructions and follow the stated process. '*5)
                    for n in range(35)]
        item=self.item(32,kind='announcements')
        item.update(title='Mandatory group announcement',text='\n\n'.join(paragraphs),assessment={},source='https://canvas.example/announcement/32')
        self.index(item);self.dual_provider_config()
        atomic(self.root/'content_briefs/retries.json',{content_hash(item):{
            'attempts':3,'total_attempts':6,'attempts_by_provider':{'provider_alpha':3,'provider_beta':3},
            'provider':'provider_beta','provider_floor':1,'reason':'translation_too_short','retry_after':0,'exhausted':True}})
        seen=[]
        def fake_call(provider,payload,key):
            request=payload['items'][0];seen.append((provider['id'],request['task'],[p['id'] for p in request['paragraphs']]))
            rows=[{'id':p['id'],'zh':'这是一段完整的中文翻译，保留全部原意、条件和要求。'*8}
                  for p in request['paragraphs']]
            if request['task']=='segment_translation':
                # Accept the old prompt's bare, exact-key single-item shape.
                return {'key':item['key'],'translated_paragraphs':rows},{}
            return {'items':[{'key':item['key'],'title_zh':'重要分组公告','summary_zh':'请阅读完整公告并按要求准备。',
                              'importance':'important','evidence_quotes':['Mandatory group announcement'],
                              'steps':[],'translated_paragraphs':rows}]},{}
        with self.offline(None),patch('study_briefs.call_provider',side_effect=fake_call):
            for _ in range(len(translation_segments(item))):
                self.assertTrue(self.worker.run_batch())
        saved=brief(self.root,item)
        self.assertEqual(saved['status'],'ready')
        self.assertEqual(saved['translation_plan'],'segmented')
        self.assertEqual(saved['paragraphs_expected'],35)
        self.assertEqual(len(saved['translated_text'].split('\n\n')),35)
        self.assertEqual(len(seen),len(translation_segments(item)))
        self.assertEqual({provider for provider,_,_ in seen},{'provider_alpha'})
        self.assertFalse(self.worker.failure_state(item['key'])['status']=='manual_retry_required')
        self.assertFalse(segment_cache_path(self.root,item).exists())

    def test_old_segmented_retry_reopens_primary_without_losing_completed_chunk(self):
        item=self.item(320,kind='announcements')
        item.update(title='Mandatory course notice',assessment={},text='\n\n'.join(
            'Students must read this important instruction. '*30 for _ in range(12)))
        cached={'source_hash':content_hash(item),'plan_version':1,'segment_ids':[['0']],
                'translations':{'0':'已完成的第一段翻译'},'completed_segments':[0],
                'metadata':{'summary_zh':'已完成的摘要'}}
        atomic(segment_cache_path(self.root,item),cached)
        previous={'strategy':'segmented','segment_plan_version':1,'provider':'provider_beta',
                  'provider_floor':1,'attempts_by_provider':{'provider_alpha':3,'provider_beta':2},
                  'full_attempts_by_provider':{'provider_alpha':3,'provider_beta':3},'retry_after':time.time()+600}
        revised=normalize_retry_for_item(previous,item,['provider_alpha','provider_beta'],'provider_alpha',
                                         ['provider_alpha','provider_beta'],self.root)
        self.assertEqual(revised['provider'],'provider_alpha')
        self.assertEqual(revised['provider_floor'],0)
        self.assertEqual(revised['attempts_by_provider'],{})
        self.assertEqual(revised['full_attempts_by_provider'],previous['full_attempts_by_provider'])
        self.assertEqual(load(segment_cache_path(self.root,item)),cached)

    def test_new_whole_notice_quality_failure_switches_to_chunks_without_waiting_for_exhaustion(self):
        paragraphs=['Important notice paragraph %02d. '%n+
                    'Students must read the complete announcement and follow every stated requirement. '*5
                    for n in range(14)]
        item=self.item(34,kind='announcements');item.update(title='Mandatory course notice',text='\n\n'.join(paragraphs),assessment={})
        self.index(item);self.dual_provider_config()
        seen=[]
        def fake_call(provider,payload,key):
            request=payload['items'][0];seen.append(request.get('task','whole'))
            rows=[{'id':p['id'],'zh':'短译'} for p in request['paragraphs']]
            if request.get('task')=='segment_first':
                rows=[{'id':p['id'],'zh':'这是一段完整的中文翻译，保留全部原意、条件和要求。'*8}
                      for p in request['paragraphs']]
                return {'items':[{'key':item['key'],'title_zh':'课程通知','summary_zh':'请阅读全部课程通知。',
                                  'importance':'important','translated_paragraphs':rows}]},{}
            if request.get('task')=='segment_translation':
                return {'items':[{'key':item['key'],'translated_paragraphs':[
                    {'id':p['id'],'zh':'这是一段完整的中文翻译，保留全部原意、条件和要求。'*8}
                    for p in request['paragraphs']]}]},{}
            return {'items':[{'key':item['key'],'title_zh':'课程通知','summary_zh':'请阅读全部课程通知。',
                              'importance':'important','translated_paragraphs':rows}]},{}
        with self.offline(None),patch('study_briefs.call_provider',side_effect=fake_call):
            self.assertTrue(self.worker.run_batch())
            failure=load(self.root/'content_briefs/retries.json')[content_hash(item)]
            self.assertEqual(failure['strategy'],'segmented')
            self.assertEqual(failure['reason'],'translation_too_short_segmented')
            failure['retry_after']=0;atomic(self.root/'content_briefs/retries.json',{content_hash(item):failure})
            for _ in range(len(translation_segments(item))):
                if brief(self.root,item):break
                self.assertTrue(self.worker.run_batch())
        self.assertEqual(seen[0],'whole')
        self.assertEqual(seen[1],'segment_first')
        self.assertEqual(brief(self.root,item)['paragraphs_expected'],14)

    def test_segmented_retry_keeps_partial_translations_after_a_failed_chunk(self):
        paragraphs=['Announcement paragraph %02d. '%n + ('The assignment instructions explain the required preparation before class. '*4)
                    for n in range(24)]
        item=self.item(33,kind='announcements');item.update(title='Mandatory class announcement',text='\n\n'.join(paragraphs),assessment={})
        self.index(item);self.dual_provider_config()
        atomic(self.root/'content_briefs/retries.json',{content_hash(item):{
            'attempts':3,'attempts_by_provider':{'provider_alpha':3,'provider_beta':3},'provider':'provider_beta',
            'provider_floor':1,'reason':'translation_too_short','retry_after':0,'exhausted':True}})
        rejected_first=False
        def failing_chunk(provider,payload,key):
            nonlocal rejected_first
            request=payload['items'][0]
            rows=[{'id':p['id'],'zh':'这是一段完整的中文翻译，保留全部原意、条件和要求。'*8}
                  for p in request['paragraphs']]
            if request['task']=='segment_first' and not rejected_first:
                rejected_first=True
                return {'items':[{'key':item['key'],'title_zh':'重要课程公告','summary_zh':'请阅读公告。',
                                  'importance':'important','translated_paragraphs':[
                                      {'id':p['id'],'zh':'短译'} for p in request['paragraphs']]}]},{}
            if request['task']=='segment_first':
                return {'items':[{'key':item['key'],'title_zh':'重要课程公告','summary_zh':'请阅读公告。','importance':'important','translated_paragraphs':rows}]},{}
            raise ValueError('temporary_failure')
        with self.offline(None),patch('study_briefs.call_provider',side_effect=failing_chunk):
            self.assertTrue(self.worker.run_batch())
            failures=load(self.root/'content_briefs/retries.json');failures[content_hash(item)]['retry_after']=0
            atomic(self.root/'content_briefs/retries.json',failures)
            self.assertTrue(self.worker.run_batch())
            partial=load(segment_cache_path(self.root,item))
            self.assertTrue(partial['translations'])
            saved_failure=load(self.root/'content_briefs/retries.json')[content_hash(item)]
            self.assertEqual(saved_failure['attempts_by_provider'],{})
            self.assertEqual(saved_failure['segment_attempt_history']['provider_alpha'],1)
            self.assertTrue(self.worker.run_batch())
        after=load(segment_cache_path(self.root,item))
        self.assertEqual(after['translations'],partial['translations'])
        failure=self.worker.failure_state(item['key'])
        self.assertEqual(failure['status'],'retry_wait')
        self.assertEqual(failure['attempts'],1)
        self.assertNotEqual(failure['status'],'manual_retry_required')

    def test_segmented_failure_state_shows_manual_action_only_when_all_routes_are_exhausted(self):
        item=self.item(35,kind='announcements');item.update(title='Mandatory notice',assessment={},
            text='\n\n'.join('Notice %02d. '%n+                              'Students must read the complete instructions. '*20 for n in range(24)))
        self.index(item);self.dual_provider_config()
        atomic(self.root/'content_briefs/retries.json',{content_hash(item):{
            'strategy':'segmented','segment_plan_version':1,'attempts':3,'total_attempts':6,
            'attempts_by_provider':{'provider_alpha':3,'provider_beta':3},'provider':'provider_beta',
            'provider_floor':1,'reason':'temporary_failure','retry_after':0,'exhausted':True}})
        state=self.worker.failure_state(item['key'])
        self.assertEqual(state['status'],'manual_retry_required')
        self.assertTrue(state['can_retry'])

    def test_exhausted_needs_full_summary_retries_also_migrate_to_chunks(self):
        paragraphs=['Library notice paragraph %02d. '%n+
                    'The service schedule contains details that students should review carefully. '*3
                    for n in range(14)]
        item=self.item(36,kind='announcements');item.update(title='Library opening hours',text='\n\n'.join(paragraphs),assessment={})
        self.assertEqual(classify(item)['translation_mode'],'summary')
        atomic(cache_path(self.root,item),{'status':'needs_full','source_hash':content_hash(item),
            'title_zh':'图书馆开放时间','summary_zh':'请查看开放时间。','importance':'important','evidence_quotes':['Library opening hours']})
        retry={'attempts_by_provider':{'provider_alpha':3},'provider':'provider_alpha','reason':'incomplete_translation',
               'retry_after':0,'provider_floor':0}
        migrated=normalize_retry_for_item(retry,item,['provider_alpha','provider_beta'],'provider_alpha',
                                          ['provider_alpha','provider_beta'],self.root)
        self.assertEqual(migrated['strategy'],'segmented')
        self.assertEqual(migrated['full_attempts_by_provider'],{'provider_alpha':3})

if __name__=='__main__':unittest.main()
