"""Focused manual AI contract; synthetic source, mocked transport and Keychain only."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
import ai_organizer as ai
import rc_runtime
from sync import Store as SourceStore
from workbench_store import Store


class Workbench:
    def __init__(self, root):
        self.root = root
        self.lock = threading.RLock()
        self.store = Store(root)


class ManualAI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.wb = Workbench(self.root)
        self.source_store = SourceStore(self.root)
        self.key = 'course_1/announcements/2'
        self.raw = {'id': 2, 'title': 'Group registration',
                    'message': '<p>Please register by October 30, 2026.</p><p>Read guide.pdf.</p>',
                    'html_url': 'https://canvas.example.invalid/courses/1/discussion_topics/2'}
        self.ingest()
        self.organizer = ai.Organizer(self.wb)
        self.settings = {'action': 'ai_settings', 'enabled': True, 'provider': 'mock',
                         'base_url': 'https://api.example.invalid/v1', 'model': 'offline-extractive'}

    def tearDown(self):
        self.source_store.db.close()
        self.temp.cleanup()

    def ingest(self):
        self.source_store.ingest('course_1', 'announcements', [self.raw], 'synthetic-run')

    def save(self, **patch_values):
        return self.organizer.save(dict(self.settings, **patch_values))

    def summarize(self, **patch_values):
        body = dict(action='ai_summarize', key=self.key, consent=True, **patch_values)
        if 'preview_id' not in body:
            body['preview_id'] = self.organizer.preview(dict(action='ai_preview', key=self.key, pdfs=[]))['ai_preview']['id']
        return self.organizer.summarize(body)

    def result(self, item=None):
        item = item or ai.source(self.root, self.key)
        result = {k: [] for k in ai.SECTIONS[item['kind']]}
        result['summary'] = [{'text': '请报名小组', 'quote': 'Please register by October 30, 2026.'}]
        result['uncertain'] = ['是否适用请核对原文。']
        return result

    def test_default_disabled_and_overview_reads_neither_keys_nor_network(self):
        with patch('keychain_setup.read', side_effect=AssertionError('unexpected key read')), patch.object(ai, 'request_json', side_effect=AssertionError('unexpected network')):
            view = self.organizer.project({'tasks': [{'key': self.key}]})
            self.assertFalse(view['ai_settings']['enabled'])
            self.assertEqual(view['tasks'][0]['ai_summary']['status'], 'disabled')
            with self.assertRaisesRegex(ValueError, '^ai_disabled$'):
                self.summarize()

    def test_mock_test_and_generation_are_explicit_local_and_cached(self):
        self.save()
        with patch('keychain_setup.read', side_effect=AssertionError('unexpected key read')), patch.object(ai, 'request_json', side_effect=AssertionError('unexpected network')):
            tested = self.organizer.test({'action': 'ai_test', 'consent': True})
            self.assertEqual(tested['ai_settings']['connection']['status'], 'simulation')
            generated = self.summarize()
            self.assertEqual(generated['ai_summary']['status'], 'ready')
            self.assertTrue(generated['ai_summary']['simulation'])
            self.assertTrue(generated['ai_summary']['non_authoritative'])
            self.assertFalse(generated['cache_hit'])
            reopened = ai.Organizer(self.wb).cached(self.key)
            self.assertEqual(reopened, generated['ai_summary'])
            self.assertTrue(self.summarize()['cache_hit'])
            self.assertFalse(self.summarize(retry=True)['cache_hit'])

    def test_mock_empty_configuration_and_always_available_disable(self):
        saved = self.save(base_url='', model='')
        self.assertEqual(saved['ai_settings']['model'], 'offline-extractive')
        self.assertEqual(self.summarize()['ai_summary']['status'], 'ready')
        disabled = self.save(enabled=False, base_url='invalid endpoint', model='invalid model')
        self.assertFalse(disabled['ai_settings']['enabled'])

    def test_source_retains_actual_safe_links_without_fetching_or_signed_secrets(self):
        self.raw['message'] += '<p><a href="/courses/1/files/3?download=1">Guide PDF</a> <a href="https://files.invalid/private?access_token=secret">private</a></p>'
        self.ingest()
        item = ai.source(self.root, self.key)
        self.assertIn('Guide PDF: https://canvas.example.invalid/courses/1/files/3?download=1', item['source']['body'])
        self.assertNotIn('access_token', item['source']['body'])
        self.assertNotIn('secret', item['source']['body'])

    def test_source_and_personal_state_untouched(self):
        self.wb.store.save_state(self.key, {'status': 'doing', 'due_at': 'personal'})
        before = self.source_store.db.execute('select * from objects').fetchall()
        self.save(); self.summarize()
        self.assertEqual(before, self.source_store.db.execute('select * from objects').fetchall())
        self.assertEqual(self.wb.store.task_states()[self.key], {'status': 'doing', 'due_at': 'personal'})

    def test_cache_invalidates_source_provider_endpoint_model_and_version(self):
        self.save(); self.summarize()
        self.raw['message'] += '<p>Changed.</p>'; self.ingest()
        self.assertEqual(self.organizer.cached(self.key)['status'], 'stale')
        self.summarize()
        for changed in ({'model': 'other'}, {'base_url': 'https://other.example.invalid/v1'}, {'provider': 'compatible'}):
            self.save(**changed)
            self.assertEqual(self.organizer.cached(self.key)['status'], 'stale')
        self.save(); self.summarize()
        with patch.object(ai, 'PROMPT_VERSION', 'future'):
            self.assertEqual(self.organizer.cached(self.key)['status'], 'stale')

    def test_disabled_preserves_existing_derived_cache_without_calls(self):
        self.save(); generated = self.summarize()['ai_summary']
        self.save(enabled=False)
        self.assertEqual(self.organizer.cached(self.key), generated)

    def test_consent_required_for_test_generation_and_retries(self):
        self.save()
        for body in ({'action': 'ai_test'}, {'action': 'ai_test', 'consent': 1}):
            with self.assertRaisesRegex(ValueError, '^ai_consent_required$'):
                self.organizer.test(body)
        for body in ({'action': 'ai_summarize', 'key': self.key}, {'action': 'ai_summarize', 'key': self.key, 'consent': True, 'retry': 1}):
            with self.assertRaisesRegex(ValueError, '^ai_consent_required$'):
                self.organizer.summarize(body)

    def test_dedicated_endpoint_keychain_only_and_no_plaintext_setting(self):
        with patch('keychain_setup.save') as save, patch('keychain_setup.inspect_credential', return_value={'status': 'present'}) as inspect:
            answer = self.save(provider='compatible', model='test/model', api_key='synthetic-private-key')
            expected = 'io.github.537lab.campuskeep.rc53.ai.' + hashlib.sha256(self.settings['base_url'].encode()).hexdigest()[:24]
            save.assert_called_once_with('synthetic-private-key', expected)
            inspect.assert_called_once_with(expected)
            self.assertEqual(answer['ai_settings']['credential_status'], 'present')
        with self.wb.store.db() as db:
            stored = db.execute('select body from settings').fetchall()
        self.assertNotIn('synthetic-private-key', repr(stored))
        self.assertNotIn('api_key', repr(answer))
        self.assertNotEqual(ai.service(dict(self.settings, base_url='https://other.invalid/v1')), expected)

    def test_keychain_error_sanitized_and_settings_not_saved(self):
        with patch('keychain_setup.save', side_effect=RuntimeError('private-key provider-response')):
            with self.assertRaisesRegex(ValueError, '^ai_key_save_failed$'):
                self.save(provider='compatible', api_key='synthetic-key')
        self.assertFalse(self.organizer.snapshot()['enabled'])

    def test_test_gets_models_without_source_or_paid_generation(self):
        self.save(provider='compatible', model='model-one')
        with patch('keychain_setup.read', return_value='synthetic-key') as key, patch.object(ai, 'request_json', return_value={'data': [{'id': 'model-one'}, {'id': 'bad\nvalue'}]}) as transport:
            tested = self.organizer.test({'action': 'ai_test', 'consent': True})
            self.assertEqual(tested['ai_settings']['connection']['models'], ['model-one'])
            self.assertEqual(transport.call_args.args[1:], ('/models', 'synthetic-key'))
            self.assertEqual(key.call_args.args, (ai.service(self.organizer.snapshot()),))

    def test_models_can_be_tested_before_selection_but_generation_requires_model(self):
        self.save(provider='compatible', model='')
        with patch('keychain_setup.read', return_value='synthetic-key'), patch.object(ai, 'request_json', return_value={'data': [{'id': 'choose-me'}]}) as transport:
            self.assertTrue(self.organizer.test({'action': 'ai_test', 'consent': True})['ok'])
            with self.assertRaisesRegex(ValueError, '^ai_invalid_model$'):
                self.summarize()
            self.assertEqual(transport.call_count, 1)

    def test_compatible_generation_uses_selected_model_and_only_cached_source_text(self):
        self.save(provider='compatible', model='selected/model')
        expected = self.result()
        with patch('keychain_setup.read', return_value='synthetic-key'), patch.object(ai, 'request_json', return_value={'choices': [{'message': {'content': json.dumps(expected)}}]}) as transport:
            generated = self.summarize()
            args = transport.call_args.args
            self.assertEqual(args[1], '/chat/completions')
            self.assertEqual(args[3]['model'], 'selected/model')
            sent = json.loads(args[3]['messages'][1]['content'])
            self.assertEqual(sent['source']['body'], 'Please register by October 30, 2026.\nRead guide.pdf.')
            self.assertNotIn('submission', sent)
            self.assertEqual(generated['ai_summary']['result']['summary'][0]['text'], expected['summary'][0]['text'])
            self.assertEqual(generated['ai_summary']['result']['summary'][0]['quote'], expected['summary'][0]['quote'])
            self.assertEqual(generated['ai_summary']['result']['summary'][0]['source'], 'canvas')
            self.assertFalse(generated['ai_summary']['simulation'])

    def test_unsupported_evidence_rejected_and_failure_never_retried_implicitly(self):
        self.save(provider='compatible', model='model')
        invalid = self.result(); invalid['summary'][0]['quote'] = 'Invented requirement'
        with patch('keychain_setup.read', return_value='synthetic-key'), patch.object(ai, 'request_json', return_value={'choices': [{'message': {'content': json.dumps(invalid)}}]}) as transport:
            first = self.summarize()
            self.assertEqual(first['ai_summary']['error'], 'ai_unsupported_evidence')
            self.assertEqual(self.summarize()['ai_summary']['status'], 'failed')
            self.organizer.project({'activities': [{'key': self.key}]})
            self.assertEqual(transport.call_count, 1)
            self.summarize(retry=True)
            self.assertEqual(transport.call_count, 2)

    def test_provider_failure_never_echoes_details(self):
        self.save(provider='compatible', model='model')
        with patch('keychain_setup.read', return_value='synthetic-key'), patch.object(ai, 'request_json', side_effect=RuntimeError('synthetic-key https://provider.invalid/private')) as transport:
            first = self.summarize()
            self.assertEqual(first['ai_summary']['error'], 'ai_generation_failed')
            self.assertNotIn('synthetic-key', repr(first))
            self.assertNotIn('provider.invalid/private', repr(first))
            self.assertEqual(transport.call_count, 1)

    def test_dates_exact_mentions_and_schema_specific_sections(self):
        item = ai.source(self.root, self.key)
        valid = self.result(item)
        valid['dates'] = [{'text': 'October 30, 2026', 'quote': 'Please register by October 30, 2026.'}]
        ai.validate(valid, item)
        valid['dates'][0]['text'] = '2026-10-30'
        with self.assertRaisesRegex(ValueError, '^ai_unsupported_evidence$'):
            ai.validate(valid, item)
        self.source_store.ingest('course_1', 'assignments', [{'id': 3, 'name': 'Assignment', 'description': '<p>Submit one PDF.</p>'}], 'synthetic')
        assignment = ai.source(self.root, 'course_1/assignments/3')
        output = ai.offline_result(assignment)
        self.assertEqual(set(output), {'summary', 'deliverables', 'constraints', 'steps', 'submission', 'uncertain'})
        self.assertEqual(output['deliverables'], [])

    def test_invalid_endpoint_and_model_do_not_touch_keys(self):
        with patch('keychain_setup.save', side_effect=AssertionError('unexpected key save')):
            for url in ('http://provider.invalid/v1', 'https://a:b@provider.invalid/v1', 'https://provider.invalid/v1?key=foo', 'https://provider.invalid/v1#frag', 'https://provider.invalid/a/../v1'):
                with self.assertRaisesRegex(ValueError, '^ai_invalid_endpoint$'):
                    self.save(base_url=url, api_key='synthetic-key')
            with self.assertRaisesRegex(ValueError, '^ai_invalid_model$'):
                self.save(provider='compatible', model='invalid model')
        self.assertEqual(ai.endpoint('http://127.0.0.1:8080/v1/'), 'http://127.0.0.1:8080/v1')

    def test_corrupt_or_oversized_raw_source_never_sent(self):
        self.save()
        with self.source_store.db:
            self.source_store.db.execute("update objects set hash='incorrect'")
        with self.assertRaisesRegex(ValueError, '^ai_source_unavailable$'):
            self.summarize()
        self.raw['message'] = 'x' * 12001; self.ingest()
        with self.assertRaisesRegex(ValueError, '^ai_source_too_large$'):
            self.summarize()

    def test_concurrent_manual_operation_is_rejected(self):
        self.save()
        with self.organizer.exclusive():
            with self.assertRaisesRegex(ValueError, '^ai_busy$'):
                self.summarize()


class Transport(unittest.TestCase):
    def test_response_size_and_time_limits_close_capability(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read1(self, limit): return b'x' * (ai.MAX_RESPONSE_BYTES + 1)
        with patch.object(ai.urllib.request, 'build_opener') as build:
            build.return_value.open.return_value = Response()
            with self.assertRaisesRegex(ValueError, '^ai_response_too_large$'):
                ai.request_json({'base_url': 'https://api.example.invalid/v1'}, '/models', 'synthetic-key')
            with patch.object(ai.time, 'monotonic', side_effect=[0, ai.TIMEOUT_SECONDS + 1]):
                with self.assertRaisesRegex(ValueError, '^ai_timeout$'):
                    ai.request_json({'base_url': 'https://api.example.invalid/v1'}, '/models', 'synthetic-key')
        self.assertFalse(getattr(rc_runtime._network, 'enabled', False))

    def test_redirect_is_refused_before_following_destination(self):
        request = ai.urllib.request.Request('https://api.example.invalid/v1/models')
        with self.assertRaises(urllib.error.HTTPError):
            ai.NoRedirect().redirect_request(request, None, 302, 'redirect', {}, 'https://other.invalid/private')

    def test_transport_scopes_network_and_sets_post_headers_without_redirects(self):
        class Response:
            def __init__(self): self.blocks = [b'{"ok":true}', b'']
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read1(self, limit):
                self.assert_network = getattr(rc_runtime._network, 'enabled', False)
                if not self.assert_network: raise AssertionError('network capability missing')
                return self.blocks.pop(0)
        response = Response()
        class Opener:
            def open(inner, request, timeout):
                self.assertTrue(getattr(rc_runtime._network, 'enabled', False))
                self.assertEqual(request.full_url, 'https://api.example.invalid/v1/chat/completions')
                self.assertEqual(request.get_method(), 'POST')
                self.assertEqual(request.get_header('Authorization'), 'Bearer synthetic-key')
                self.assertEqual(timeout, ai.TIMEOUT_SECONDS)
                return response
        with patch.object(ai.urllib.request, 'build_opener', return_value=Opener()) as build:
            self.assertEqual(ai.request_json({'base_url': 'https://api.example.invalid/v1'}, '/chat/completions', 'synthetic-key', {'model': 'm'}), {'ok': True})
            self.assertIsInstance(build.call_args.args[0], ai.NoRedirect)
        self.assertFalse(getattr(rc_runtime._network, 'enabled', False))

    def test_http_errors_are_sanitized_and_scope_closes(self):
        error = urllib.error.HTTPError('https://private.invalid', 401, 'secret provider body', {}, None)
        with patch.object(ai.urllib.request, 'build_opener') as build:
            build.return_value.open.side_effect = error
            with self.assertRaisesRegex(ValueError, '^ai_auth_failed$'):
                ai.request_json({'base_url': 'https://api.example.invalid/v1'}, '/models', 'synthetic-key')
        self.assertFalse(getattr(rc_runtime._network, 'enabled', False))


if __name__ == '__main__':
    unittest.main()
