import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import reminder_policy as policy
import reminder_preferences as prefs
from workbench_server import Workbench, Handler

class Selection(unittest.TestCase):
    def setUp(self):
        self.now = 2000000000
        self.rows = policy.examples(self.now)
        self.values = copy.deepcopy(policy.DEFAULTS)
    def result(self, **patches):
        return policy.preview(self.rows, dict(self.values, **patches), now=self.now)
    def test_default_counts_and_all_exclusions_have_reasons(self):
        result = self.result()
        self.assertEqual((result['total'], result['included'], result['excluded']), (13, 6, 7))
        self.assertEqual(sum(i['included'] for i in result['items']), result['included'])
        self.assertTrue(all(i['reason_labels'] for i in result['items'] if not i['included']))
        self.assertFalse(result['external_writes']);self.assertFalse(result['policy_applied_to_native'])
    def test_each_category_and_empty_selection(self):
        for category in policy.LABELS:
            result = self.result(categories=[category], types=['canvas'])
            expected = {'graded':1, 'important':2, 'review':1, 'routine':1, 'optional':1}[category]
            self.assertEqual(result['included'], expected)
        self.assertEqual(self.result(categories=[], types=['canvas'])['included'], 0)
    def test_each_type_and_unclassified_personal_tasks(self):
        self.assertEqual(self.result(types=['manual'], categories=[])['included'], 1)
        self.assertEqual(self.result(types=['notice_followup'])['included'], 1)
        self.assertEqual(self.result(types=['canvas'])['included'], 4)
        self.assertEqual(self.result(types=[])['included'], 0)
    def test_course_exact_identity_and_unknown_collision_fail_closed(self):
        self.assertEqual(self.result(excluded_course_ids=['9002'])['included'], 5)
        self.assertEqual(self.result(excluded_course_ids=['9001'])['included'], 2)
        other = dict(self.rows[0], key='group_9001/assignments/1', course='DEMO1001')
        result = policy.preview([other],dict(self.values,excluded_course_ids=['9001']),now=self.now)
        self.assertIn('course_unknown', result['items'][0]['reasons'])
        self.assertEqual(policy.course_id(dict(self.rows[0],course='same label')), '9001')
    def test_submitted_graded_pending_review_excused_and_toggle(self):
        for state in ('submitted', 'graded', 'pending_review', 'excused'):
            row = dict(self.rows[0], canvas_submission_value=state)
            self.assertIn('submitted',policy.preview([row],self.values,now=self.now)['items'][0]['reasons'])
            self.assertEqual(policy.preview([row],dict(self.values,exclude_submitted=False),now=self.now)['included'],1)
        row = dict(self.rows[0],canvas_submission='本轮确认：已豁免')
        self.assertIn('submitted',policy.preview([row],self.values,now=self.now)['items'][0]['reasons'])
    def test_local_completion_is_separate_from_canvas_submission(self):
        result = self.result(exclude_local_done=False)
        self.assertEqual(result['included'], 7)
        item = next(i for i in self.result()['items'] if '个人勾选' in i['title'])
        self.assertIn('local_done',item['reasons']);self.assertNotIn('submitted',item['reasons'])
        self.assertEqual(self.result(exclude_submitted=False)['included'], 7)
    def test_combinations_and_no_double_counting(self):
        result = self.result(categories=['important'],types=['canvas'],excluded_course_ids=['9001'])
        self.assertEqual(result['included'], 1)
        self.assertEqual(result['total'], result['included']+result['excluded'])
        self.assertTrue(any(len(i['reasons'])>1 for i in result['items']))
    def test_unknown_degraded_stale_cannot_be_waived(self):
        for state in ('UNKNOWN','DEGRADED','STALE',None):
            row = dict(self.rows[0],native_source_trust=state)
            result = policy.preview([row],dict(self.values,exclude_submitted=False,exclude_local_done=False),now=self.now)
            self.assertEqual(result['included'],0);self.assertIn('source_unknown',result['items'][0]['reasons'])
        for confirmation in ({},None,{'status':'current','confirmed_in_generation':True,'trust_status':'DEGRADED'}):
            row = dict(self.rows[0],submission_confirmation=confirmation)
            result = policy.preview([row],dict(self.values,exclude_submitted=False),now=self.now)
            self.assertIn('submission_unknown',result['items'][0]['reasons'])
    def test_no_deadline_probe_or_date_authority_promotion(self):
        row=dict(self.rows[0],due_basis='effective_user_due',deadline_authoritative=True)
        with patch('deadline_authority.at_read',side_effect=AssertionError('no probe')):
            result=policy.preview([row],self.values,now=self.now)
        self.assertIn('date_unknown',result['items'][0]['reasons'])
        self.assertEqual(policy.preview([self.rows[0]],self.values,now=self.now)['included'],1)
    def test_missing_targets_disabled_unknown_categories_and_types(self):
        for patches, reason in [({'due_epoch':None},'no_target'),({'due_epoch':float('nan')},'no_target'),({'native_enabled':False},'disabled'),({'policy':{}},'category_unknown'),({'kind':'other'},'type_unknown')]:
            result=policy.preview([dict(self.rows[0],**patches)],self.values,now=self.now)
            self.assertIn(reason,result['items'][0]['reasons'])
        row=dict(self.rows[0],due_epoch=None,snooze_until=self.now+3600)
        self.assertEqual(policy.preview([row],self.values,now=self.now)['included'],1)
    def test_unavailable_policy_never_means_export_all(self):
        result=policy.preview(self.rows,None,now=self.now)
        self.assertEqual(result['included'],0)
        self.assertEqual(result['reason_counts'],{'policy_unknown':13})
    def test_preview_whitelist_no_secret_or_mutation(self):
        rows=copy.deepcopy(self.rows);rows[0].update(note='SECRET-CANARY',source='https://private.example',token='SECRET-CANARY')
        before=copy.deepcopy(rows)
        result=policy.preview(rows,self.values,now=self.now)
        self.assertNotIn('SECRET-CANARY',json.dumps(result));self.assertNotIn('private.example',json.dumps(result))
        self.assertEqual(rows,before)
    def test_invalid_policy_dimensions(self):
        bad=[None, [], {}, dict(self.values,secret='SECRET-CANARY')]
        for key in ('categories','types','excluded_course_ids'):
            bad += [dict(self.values,**{key:v}) for v in (None,True,'all',[1],[{}],['unknown'],['9001','9001'])]
        bad += [dict(self.values,excluded_course_ids=['0']),dict(self.values,excluded_course_ids=['../']),dict(self.values,excluded_course_ids=['1']*51)]
        for key in ('exclude_submitted','exclude_local_done'):
            bad += [dict(self.values,**{key:v}) for v in (0,1,'false',None)]
        for value in bad:
            with self.subTest(value=value),self.assertRaises(ValueError):policy.validate(value)
    def test_defaults_not_mutable_through_snapshot(self):
        first=policy.validate(policy.DEFAULTS);first['categories'].clear()
        self.assertEqual(policy.DEFAULTS['categories'],['graded','important','review'])

class Persistence(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.addCleanup(patch.stopall)
        patch('ui_preferences.base_dir',return_value=self.root).start()
        self.path=self.root/prefs.FILE
        self.values=copy.deepcopy(policy.DEFAULTS)
    def save(self, values=None, revision=None):
        return prefs.save({'values':self.values if values is None else values,'revision':prefs.snapshot()['revision'] if revision is None else revision})
    def test_default_save_reload_independent_display_store(self):
        import ui_preferences
        self.assertFalse(self.path.exists());self.assertEqual(prefs.snapshot()['values'],self.values)
        self.values.update(excluded_course_ids=['42'],categories=['important'])
        self.assertEqual(self.save(),prefs.snapshot());self.assertEqual(self.path.stat().st_mode&0o777,0o600)
        self.assertEqual(ui_preferences.snapshot()['status'],'DEFAULT')
        self.assertFalse((self.root/ui_preferences.FILE).exists())
    def test_invalid_value_rollback_and_corrupt_unknown(self):
        self.save();before=self.path.read_bytes()
        with self.assertRaises(ValueError):self.save(dict(self.values,categories=['secret']))
        self.assertEqual(self.path.read_bytes(),before)
        self.path.write_text('{"secret":"SECRET-CANARY"}')
        result=prefs.snapshot();self.assertEqual(result['status'],'UNKNOWN');self.assertFalse(result['writable'])
        self.assertNotIn('SECRET-CANARY',json.dumps(result))
        with self.assertRaises(ValueError):self.save(revision='missing')
        self.assertEqual(self.path.read_text(),'{"secret":"SECRET-CANARY"}')
    def test_replace_and_flush_failure_previous_bytes_preserved(self):
        self.save();before=self.path.read_bytes()
        for target in ('reminder_preferences.os.replace','reminder_preferences.os.fsync'):
            with patch(target,side_effect=OSError('SECRET-CANARY')):
                with self.assertRaisesRegex(ValueError,'^preferences_unavailable$'):self.save(dict(self.values,types=[]))
            self.assertEqual(self.path.read_bytes(),before)
            self.assertFalse(any(p.name.startswith('.') for p in self.root.iterdir()))
    def test_stale_revision_and_concurrent_writers(self):
        import concurrent.futures
        def attempt(i):
            try:self.save(dict(self.values,excluded_course_ids=[str(i)]),'missing');return 'saved'
            except ValueError as e:return str(e)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:results=list(pool.map(attempt,(42,43)))
        self.assertEqual(sorted(results),['preferences_conflict','saved'])
        before=self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'preferences_conflict'):self.save(revision='missing')
        self.assertEqual(self.path.read_bytes(),before)
    def test_nonregular_destinations_and_alias_lock_rejected(self):
        target=self.root/'secret';target.write_text('SECRET-CANARY')
        for kind in ('symlink','hardlink','directory','fifo'):
            if kind=='symlink':self.path.symlink_to(target)
            elif kind=='hardlink':os.link(target,self.path)
            elif kind=='directory':self.path.mkdir()
            else:os.mkfifo(self.path)
            self.assertEqual(prefs.snapshot()['status'],'UNKNOWN')
            with self.assertRaises(ValueError):self.save(revision='missing')
            self.path.rmdir() if kind=='directory' else self.path.unlink()
        (self.root/(prefs.FILE+'.lock')).unlink(missing_ok=True)
        (self.root/(prefs.FILE+'.lock')).symlink_to(target)
        with self.assertRaises(ValueError):self.save()
        self.assertEqual(target.read_text(),'SECRET-CANARY')
    def request(self,path='/api/reminders-policy',payload=None,valid=True,origin='http://127.0.0.1:18474',token='synthetic-nonce'):
        h=Handler.__new__(Handler);h.path=path;h.server=SimpleNamespace(wb=SimpleNamespace(token='synthetic-nonce'))
        raw=json.dumps(payload).encode();h.headers={'Host':'127.0.0.1:18474','Origin':origin,'X-Canvas-Study-Token':token,'Content-Length':str(len(raw))}
        h.rfile=io.BytesIO(raw);h.reply=lambda *args:args;h.valid_host=lambda:valid
        return Handler.do_POST(h)
    def test_authenticated_save_and_bad_host_origin_nonce(self):
        payload={'values':self.values,'revision':'missing'}
        for options in ({'valid':False},{'origin':'https://elsewhere.example'},{'token':'wrong'}):
            self.assertEqual(self.request(payload=payload,**options)[0],403)
        self.assertFalse(self.path.exists());self.assertEqual(self.request(payload=payload)[0],200)
    def test_actual_preview_router_no_store_native_network_secrets(self):
        wb=Workbench.__new__(Workbench);wb.token='synthetic-nonce';wb.root=self.root
        before=list(self.root.iterdir())
        with patch('settings.load_config',side_effect=AssertionError('no config')),patch('workbench_store.Store.tasks',side_effect=AssertionError('no store')),patch('native_reminders.Bridge.call',side_effect=AssertionError('no native')),patch('subprocess.run',side_effect=AssertionError('no process')),patch('socket.socket',side_effect=AssertionError('no network')):
            h=Handler.__new__(Handler);h.path='/api/reminders-preview';h.server=SimpleNamespace(wb=wb);h.valid_host=lambda:True;h.reply=lambda *args:args
            code,result=Handler.do_GET(h)
            self.assertEqual(code,200);self.assertEqual(result['dataset'],'LOCAL_UNAVAILABLE')
            self.assertIsNone(result['total']);self.assertIsNone(result['included'])
            self.save()
        self.assertNotIn('SECRET-CANARY',json.dumps(result))
        self.assertNotIn(str(self.root),json.dumps(result))
        self.assertEqual(before,[])
    def test_preview_bad_policy_file_blocks_all_and_sanitizes(self):
        self.path.write_text('SECRET-CANARY')
        wb=Workbench.__new__(Workbench);wb.token='synthetic-nonce';wb.root=self.root
        result=wb.reminders_preview()
        self.assertIsNone(result['included']);self.assertEqual(result['preferences']['status'],'UNKNOWN')
        self.assertNotIn('SECRET-CANARY',json.dumps(result))
