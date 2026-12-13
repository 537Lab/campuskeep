"""Offline regressions with synthetic source; no real OAuth operations."""
import copy
from contextlib import closing, nullcontext
import ai_organizer
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

import content_organizer
import study_briefs as briefs


class MemorySettings:
    def __init__(self):
        self.values = {}

    def setting(self, key, default=None):
        return copy.deepcopy(self.values.get(key, default))

    def set_setting(self, key, value):
        self.values[key] = copy.deepcopy(value)


class OrganizerRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ai = ai_organizer

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.key = 'course_1/announcements/2'
        with closing(sqlite3.connect(self.root / 'history.sqlite3')) as db, db:
            db.execute('create table objects(scope, kind, id, body, hash, last_seen)')
        self.ingest('Please register by October 30, 2026.')
        self.wb = types.SimpleNamespace(root=self.root, lock=threading.RLock(), store=MemorySettings())
        self.addCleanup(patch.stopall)
        patch.object(self.ai, 'OAuthManager', return_value=types.SimpleNamespace(status=lambda: {})).start()
        patch('app_channels.configured_channel', return_value=None).start()
        patch.object(self.ai, 'service', return_value='synthetic-service').start()
        self.organizer = self.ai.Organizer(self.wb)
        self.organizer.secret = Mock(return_value='synthetic-key')
        self.organizer.save(dict(enabled=True, provider='compatible',
                                 base_url='https://example.invalid/v1', model='synthetic-model'))
        self.result = {'summary': [{'text': '请报名', 'quote': 'Please register by October 30, 2026.',
                                    'source': 'canvas'}], 'uncertain': []}

    def ingest(self, message):
        raw = json.dumps({'title': 'Synthetic notice', 'message': '<p>' + message + '</p>'})
        import hashlib
        with closing(sqlite3.connect(self.root / 'history.sqlite3')) as db, db:
            db.execute('delete from objects')
            db.execute('insert into objects values(?,?,?,?,?,?)',
                       ('course_1', 'announcements', '2', raw, hashlib.sha256(raw.encode()).hexdigest(), 'synthetic'))

    def call(self, **kwargs):
        override = kwargs.get('override')
        preview = self.organizer.preview(dict(key=self.key, pdfs=[], override=override))['ai_preview']
        return self.organizer.summarize(dict(key=self.key, consent=True, preview_id=preview['id'], **kwargs))

    def completion(self):
        return {'choices': [{'message': {'content': json.dumps(self.result)}, 'finish_reason': 'stop'}]}

    def test_project_invalidates_changed_source_and_model_and_prompt(self):
        with patch.object(self.ai, 'request_json', return_value=self.completion()):
            self.call()
        original_config = self.wb.store.setting(self.ai.SETTINGS_KEY)
        for change in ('source', 'model', 'prompt'):
            with self.subTest(change=change):
                self.ingest('Please register by October 30, 2026.')
                self.wb.store.set_setting(self.ai.SETTINGS_KEY, original_config)
                if change == 'source':
                    self.ingest('Register by November 2, 2026 instead.')
                elif change == 'model':
                    config = self.wb.store.setting(self.ai.SETTINGS_KEY)
                    config['model'] = 'changed-model'
                    self.wb.store.set_setting(self.ai.SETTINGS_KEY, config)
                else:
                    patch.object(self.ai, 'PROMPT_VERSION', 'changed-prompt').start()
                view = self.organizer.project({'news': [{'key': self.key}]})
                self.assertEqual(view['news'][0]['ai_summary']['status'], 'stale')
                self.assertNotIn('result', view['news'][0]['ai_summary'])

    def test_cache_and_preview_bind_effort_and_tier(self):
        for name, value in (('reasoning_effort', 'high'), ('service_tier', 'fast')):
            with self.subTest(name=name):
                preview = self.organizer.preview(dict(key=self.key, pdfs=[]))['ai_preview']
                with patch.object(self.ai, 'request_json') as request:
                    with self.assertRaisesRegex(ValueError, '^ai_preview_changed$'):
                        self.organizer.summarize(dict(key=self.key, consent=True,
                            preview_id=preview['id'], override={name: value}))
                    request.assert_not_called()
        with patch.object(self.ai, 'request_json', return_value=self.completion()) as request:
            self.assertFalse(self.call()['cache_hit'])
            self.assertFalse(self.call(override={'reasoning_effort': 'high'})['cache_hit'])
            self.assertFalse(self.call(override={'service_tier': 'fast'})['cache_hit'])
        self.assertEqual(request.call_count, 3)

    def test_disabled_sections_are_removed_from_provider_and_simulated_results(self):
        self.result['translation'] = [{'text': '请报名', 'quote': self.result['summary'][0]['quote']}]
        for provider in ('compatible', 'mock'):
            with self.subTest(provider=provider):
                config = self.wb.store.setting(self.ai.SETTINGS_KEY)
                config['provider'] = provider
                self.wb.store.set_setting(self.ai.SETTINGS_KEY, config)
                with patch.object(self.ai, 'request_json', return_value=self.completion()):
                    translated = self.call(override={'enable_summary': False, 'enable_translate': True})
                    self.assertTrue(translated['ok'])
                    self.assertEqual(translated['ai_summary']['result']['summary'], [])
                    summarized = self.call(override={'enable_summary': True, 'enable_translate': False})
                    self.assertEqual(summarized['ai_summary']['result']['translation'], [])

    def test_unknown_quote_and_invented_date_do_not_become_ready(self):
        for field, row in (('summary', {'text': '支付费用', 'quote': 'Pay a fee.', 'source': 'canvas'}),
                           ('dates', {'text': 'November 1, 2026', 'quote': self.result['summary'][0]['quote']})):
            with self.subTest(field=field):
                self.result = {field: [row]}
                with patch.object(self.ai, 'request_json', return_value=self.completion()):
                    answer = self.call(retry=True)
                self.assertFalse(answer['ok'])
                self.assertEqual(answer['ai_summary']['error'], 'ai_unsupported_evidence')

    def test_invalid_request_is_not_repeated_with_silently_dropped_options(self):
        with patch.object(self.ai, 'request_json', side_effect=ValueError('ai_invalid_request')) as request:
            answer = self.call(override={'reasoning_effort': 'high', 'service_tier': 'fast'})
            repeated = self.call(override={'reasoning_effort': 'high', 'service_tier': 'fast'})
        self.assertFalse(answer['ok'])
        self.assertFalse(repeated['ok'])
        self.assertTrue(repeated['cache_hit'])
        self.assertEqual(answer['ai_summary']['error'], 'ai_invalid_request')
        self.assertEqual(request.call_count, 1)

    def test_failed_refresh_remains_failed_on_cache_hit(self):
        with patch.object(self.ai, 'request_json', return_value=self.completion()):
            first = self.call()
        with patch.object(self.ai, 'request_json', side_effect=ValueError('ai_timeout')) as request:
            self.assertFalse(self.call(retry=True)['ok'])
            cached = self.call()
        self.assertEqual(request.call_count, 1)
        self.assertTrue(cached['cache_hit'])
        self.assertFalse(cached['ok'])
        self.assertEqual(cached['ai_summary']['result'], first['ai_summary']['result'])

    def test_preview_and_generate_prepare_evidence_once_each(self):
        with patch.object(self.organizer, 'prepare', wraps=self.organizer.prepare) as prepare, \
             patch.object(self.ai, 'request_json', return_value=self.completion()) as request:
            self.assertTrue(self.call()['ok'])
        self.assertEqual(prepare.call_count, 2)
        self.assertEqual(request.call_count, 1)

    def test_batch_keeps_selected_pdf_scope(self):
        self.key = 'course_1/assignments/2'
        with closing(sqlite3.connect(self.root / 'history.sqlite3')) as db, db:
            db.execute("update objects set kind='assignments'")
        selected = [{'key': 'a' * 64, 'start': 1, 'end': 2}]
        self.wb.store.set_setting(self.ai.SCOPE_KEY, {self.key: selected})
        # Run the worker synchronously without sockets, model calls or PDF reads.
        class ImmediateThread:
            def __init__(self, target, **kwargs):
                self.target = target
            def start(self):
                self.target()
        with patch.object(self.ai.threading, 'Thread', ImmediateThread), \
             patch.object(self.organizer, 'cached', return_value={'status': 'stale'}), \
             patch.object(self.organizer, 'preview', return_value={'ai_preview': {'id': 'synthetic'}}) as preview, \
             patch.object(self.organizer, 'summarize', return_value={'ok': True}) as summarize:
            self.organizer.summarize_batch(scope='all', consent=True)
        preview.assert_not_called()
        summarize.assert_not_called()
        self.assertEqual(self.wb.store.setting(self.ai.SCOPE_KEY)[self.key], selected)

    def test_batch_with_failed_cache_does_not_claim_everything_is_ready(self):
        class ImmediateThread:
            def __init__(self, target, **kwargs):
                self.target = target
            def start(self):
                self.target()
        with patch.object(self.ai.threading, 'Thread', ImmediateThread), \
             patch.object(self.organizer, 'cached', return_value={'status': 'failed'}), \
             patch.object(self.organizer, 'summarize') as summarize:
            result = self.organizer.summarize_batch(consent=True)
        self.assertEqual(result['ai_batch']['status'], 'failed')
        self.assertEqual(result['ai_batch']['failed'], 1)
        summarize.assert_not_called()


class BriefRegressions(unittest.TestCase):
    def test_truncated_or_refused_completion_keeps_usage_and_is_rejected(self):
        for choice in (
            {'finish_reason': 'length', 'message': {'content': '{"items": []}'}},
            {'finish_reason': 'content_filter', 'message': {'content': '{"items": []}'}},
            {'finish_reason': 'stop', 'message': {'content': '{"items": []}', 'refusal': 'Declined'}},
        ):
            with self.subTest(choice=choice):
                response = Mock()
                response.__enter__ = Mock(return_value=response)
                response.__exit__ = Mock(return_value=False)
                response.read.return_value = json.dumps({'choices': [choice], 'usage': {'total_tokens': 42}})
                opener = Mock()
                opener.open.return_value = response
                with patch('urllib.request.build_opener', return_value=opener), \
                     patch('platform_compat.safe_proxy_handler'), \
                     patch.dict(sys.modules, {'rc_runtime': types.SimpleNamespace(manual_network=nullcontext)}):
                    with self.assertRaises(briefs.ModelOutputError) as failure:
                        briefs.call_provider({'base_url': 'https://example.invalid/v1', 'model': 'synthetic'},
                                             {'items': []}, 'synthetic-key')
                self.assertEqual(failure.exception.usage, {'total_tokens': 42})

    def test_incomplete_response_is_rejected_before_accepting_json(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps({'status': 'incomplete',
            'output': [{'content': [{'type': 'output_text', 'text': '{"items": []}'}]}],
            'usage': {'total_tokens': 42}})
        opener = Mock()
        opener.open.return_value = response
        with patch('urllib.request.build_opener', return_value=opener), \
             patch('platform_compat.safe_proxy_handler'), \
             patch.dict(sys.modules, {'rc_runtime': types.SimpleNamespace(manual_network=nullcontext)}):
            with self.assertRaises(briefs.ModelOutputError) as failure:
                briefs.call_provider({'adapter': 'responses', 'base_url': 'https://example.invalid/v1',
                                      'model': 'synthetic'}, {'items': []}, 'synthetic-key')
        self.assertEqual(failure.exception.usage, {'total_tokens': 42})

    def test_missing_primary_key_loads_fallback_key_before_call(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / 'config.json'
            providers = [dict(id=name, enabled=True, consented=True, keychain_service=name,
                              base_url='https://example.invalid/v1', model='synthetic')
                         for name in ('primary', 'fallback')]
            briefs.atomic(config, {'enabled': True, 'providers': providers})
            item = dict(key='course_1/assignments/1', kind='assignments', title='Report',
                        text='Submit report.', assessment={'points_possible': 10})
            briefs.atomic(root / 'assistant_shared/STUDY_INDEX.json', {'items': [item]})
            worker = briefs.Worker(root, config)
            response = {'items': [dict(key=item['key'], title_zh='报告', summary_zh='提交报告',
                                      translated_paragraphs=[{'id': '0', 'zh': '提交报告。'}])]}
            read = Mock(side_effect=lambda service: None if service == 'primary' else 'synthetic-fallback-key')
            with patch.dict(sys.modules, {'power_state': types.SimpleNamespace(lid_state=lambda: 'open'),
                                          'keychain_setup': types.SimpleNamespace(read=read)}), \
                 patch.object(briefs, 'call_provider', return_value=(response, {})) as request, \
                 patch.object(worker, 'export'):
                worker.run_batch()
            self.assertEqual(request.call_args.args[0]['id'], 'fallback')
            self.assertEqual(request.call_args.args[2], 'synthetic-fallback-key')
            self.assertEqual(read.call_args_list, [unittest.mock.call('primary'), unittest.mock.call('fallback')])
            self.assertEqual(briefs.brief(root, item)['status'], 'ready')


class ContentRegressions(unittest.TestCase):
    def test_content_change_invalidates_and_failed_requests_need_explicit_retry(self):
        organizer = content_organizer.Organizer()
        source = {'title': 'Synthetic notice', 'body': '<p>Please read the report.</p>'}
        one = organizer.organize(source, enabled=True, requested=True)
        self.assertEqual(organizer.organize(source, enabled=True, requested=True)['attempts'], 1)
        source['body'] = '<p>Please read the changed report.</p>'
        two = organizer.organize(source, enabled=True, requested=True)
        self.assertNotEqual(one['content_hash'], two['content_hash'])
        source['body'] += '<p>Another version.</p>'
        with patch.object(content_organizer, 'simulate', side_effect=ValueError('synthetic')) as simulate:
            self.assertEqual(organizer.organize(source, enabled=True, requested=True)['status'], 'failed')
            organizer.organize(source, enabled=True, requested=True)
            self.assertEqual(simulate.call_count, 1)
            organizer.organize(source, enabled=True, requested=True, retry=True)
            self.assertEqual(simulate.call_count, 2)


if __name__ == '__main__':
    unittest.main()
