"""Wave 12B offline regressions using synthetic data and mocked providers."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import ai_organizer as ai
import offline_replay as replay
import test_dec_ai
import transcribe


class OrganizerTests(unittest.TestCase):
    ai = ai
    setUp = test_dec_ai.OrganizerRegressions.setUp
    ingest = test_dec_ai.OrganizerRegressions.ingest
    completion = test_dec_ai.OrganizerRegressions.completion

    def test_failed_summary_and_failed_refresh_keep_selected_pdf(self):
        text = self.organizer.prepare(self.key, [])
        self.key = 'course_1/assignments/2'
        text.update(key=self.key, kind='assignments')
        selected = [{'key': 'a' * 64, 'start': 1, 'end': 2}]
        pdf = dict(text, selection=selected, source_hash='pdf-hash')

        def summarize(pdfs):
            preview = self.organizer.preview(dict(key=self.key, pdfs=pdfs))['ai_preview']
            return self.organizer.summarize(dict(key=self.key, pdfs=pdfs, consent=True,
                                                  preview_id=preview['id'], retry=True))

        with patch.object(self.organizer, 'prepare', side_effect=lambda key, pdfs: pdf if pdfs else text), \
                patch.object(ai, 'request_json', return_value=self.completion()) as request:
            ready = summarize(selected)
            self.assertTrue(ready['ok'])
            request.side_effect = ValueError('ai_timeout')
            self.assertEqual(summarize([])['ai_summary']['status'], 'failed')
            self.assertEqual(self.organizer.cached(self.key), ready['ai_summary'])
            request.side_effect = None
            self.assertTrue(summarize([])['ok'])
            self.assertTrue(summarize(selected)['ok'])
            request.side_effect = ValueError('ai_timeout')
            refresh = summarize([])['ai_summary']
            self.assertEqual(refresh['status'], 'ready')
            self.assertEqual(refresh['refresh_error'], 'ai_timeout')
            self.assertEqual(self.wb.store.setting(ai.SCOPE_KEY)[self.key], selected)

    def test_connection_probe_only_saves_options_on_success(self):
        saved = self.wb.store.setting(ai.SETTINGS_KEY)
        options = dict(model='trial', reasoning_effort='high', service_tier='fast')
        with patch.object(ai, 'request_json', return_value={'data': [{'id': saved['model']}]}) as request:
            result = self.organizer.test(dict(consent=True, **options))
            self.assertFalse(result['ok'])
            current = self.wb.store.setting(ai.SETTINGS_KEY)
            self.assertEqual(current['connection']['status'], 'failed')
            self.assertEqual(current, dict(saved, connection=current['connection']))
            request.return_value = {'data': [{'id': 'trial'}]}
            self.assertTrue(self.organizer.test(dict(consent=True, **options))['ok'])
            for key, value in options.items():
                self.assertEqual(self.wb.store.setting(ai.SETTINGS_KEY)[key], value)

    def test_late_login_respects_explicit_save_even_if_already_disabled(self):
        provider = 'openai_oauth'
        self.organizer.oauth.start_login = Mock(return_value={'oauth': {}})
        for enabled in (False, False, True):
            with self.subTest(enabled=enabled):
                self.organizer.oauth_start(dict(provider=provider, consent=True))
                callback = self.organizer.oauth.start_login.call_args.kwargs['on_complete']
                self.organizer.save(dict(enabled=enabled, provider='mock'))
                saved = self.wb.store.setting(ai.SETTINGS_KEY)
                callback(provider, {})
                self.assertEqual(self.wb.store.setting(ai.SETTINGS_KEY), saved)

    def test_oauth_activation_disconnect_and_local_import(self):
        provider = 'openai_oauth'
        oauth = self.organizer.oauth
        oauth.start_login = Mock(return_value={'oauth': {}})
        oauth.status = Mock(return_value={'providers': {provider: {'connected': True}}})
        oauth.disconnect = Mock(return_value={'oauth': {}})
        oauth.import_local = Mock(return_value={'oauth': {}})
        body = dict(provider=provider, consent=True)
        self.organizer.oauth_start(body)
        callback = oauth.start_login.call_args.kwargs['on_complete']
        with self.organizer.exclusive():
            with self.assertRaisesRegex(ValueError, '^ai_busy$'):
                callback(provider, {})
            with self.assertRaisesRegex(ValueError, '^ai_busy$'):
                self.organizer.oauth_disconnect(body)
            oauth.disconnect.assert_not_called()
        callback(provider, {})
        self.assertEqual(self.organizer.snapshot()['provider'], provider)
        self.assertFalse(self.organizer.oauth_disconnect(body)['ai_settings']['enabled'])
        self.assertTrue(self.organizer.oauth_import_local(body)['ai_settings']['enabled'])

    def test_source_and_batch_read_uri_reserved_characters(self):
        root = self.root / 'history #?%20'
        root.mkdir()
        (self.root / 'history.sqlite3').rename(root / 'history.sqlite3')
        self.wb.root = root
        self.assertEqual(ai.source(root, self.key)['source_title'], 'Synthetic notice')
        with patch.object(ai.threading, 'Thread') as thread, \
                patch.object(ai, 'request_json', return_value=self.completion()):
            self.organizer.summarize_batch(consent=True)
            thread.call_args.kwargs['target']()
        self.assertEqual(self.organizer.batch_snapshot()['succeeded'], 1)


class TranscribeAndReplayTests(unittest.TestCase):
    def test_mlx_language_detection(self):
        mlx = Mock()
        run = transcribe._mlx_runner(Path('local-model'))
        with patch.dict(sys.modules, mlx_whisper=mlx, numpy=MagicMock()), patch.dict(os.environ):
            for language, expected in ((None, None), ('', None), ('  ', None), (' AuTo ', None),
                                       (' NONE ', None), (' zh ', 'zh')):
                with self.subTest(language=language):
                    run(b'\x00\x00', language, '', {})
                    self.assertEqual(mlx.transcribe.call_args.kwargs['language'], expected)

    def test_windows_root_without_posix_flags_or_getuid(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = root / 'data'
            data.mkdir()
            config = root / 'config.json'
            config.write_text(json.dumps({'rc_offline': True, 'data_root': str(data)}))
            windows_os = SimpleNamespace(open=os.open, O_RDONLY=os.O_RDONLY, fdopen=os.fdopen,
                                         fstat=os.fstat, walk=os.walk)
            with patch.object(replay, 'os', windows_os), patch.object(replay.sys, 'platform', 'win32'), \
                    patch.object(replay, 'verify_safe_tree_windows') as verify:
                self.assertEqual(replay._validate_root(root), (config, data))
                for path in (root, data, config):
                    verify.assert_any_call(path)
                verify.side_effect = ValueError('unsafe_reparse_point')
                with self.assertRaisesRegex(ValueError, 'unsafe_reparse_point'):
                    replay._validate_root(root)

    def test_html_url_requires_https_and_matching_course(self):
        endpoint = {'scope': 'course_42', 'family': 'assignments'}
        link = 'canvas.example/courses/42/assignments/1'
        replay._validate_payload(endpoint, [{'id': 1, 'html_url': 'https://' + link}])
        for url in ('http://' + link, 'javascript://' + link, '/courses/42/assignments/1',
                    'https://canvas.example/courses/43/assignments/1', 'https://[bad/courses/42/'):
            with self.subTest(url=url), self.assertRaisesRegex(replay.ReplayError, 'source_origin_mismatch'):
                replay._validate_payload(endpoint, [{'id': 1, 'html_url': url}])
