"""RC5.4 attachment identity, copied AI provenance, and channel key isolation.

Synthetic Catalogs/settings only; Keychain and network are never accessed.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
import ai_organizer as ai
import ai_pdf
from workbench_store import Store


class ChannelCredentials(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.wb = type('Workbench', (), {})()
        self.wb.root = Path(self.temp.name)
        self.wb.lock = threading.RLock()
        self.wb.store = Store(self.wb.root)
        self.ai = ai.Organizer(self.wb)
        self.config = dict(ai.DEFAULTS, enabled=True, model='synthetic-model',
                           base_url='https://api.example.invalid/v1',
                           credential_status='present', connection={'status': 'connected'})
        self.wb.store.set_setting(ai.SETTINGS_KEY, self.config)
        self.no_read = patch('keychain_setup.read', side_effect=AssertionError('Keychain access'))
        self.no_network = patch.object(ai, 'request_json', side_effect=AssertionError('network access'))
        self.no_read.start(); self.no_network.start()

    def tearDown(self):
        self.no_read.stop(); self.no_network.stop(); self.temp.cleanup()

    def test_service_namespace_is_stable_per_channel_endpoint_and_legacy_unchanged(self):
        suffix = '.ai.' + hashlib.sha256(self.config['base_url'].encode()).hexdigest()[:24]
        for channel, namespace in ((None, 'io.github.537lab.campuskeep.rc53'),
                                   ('beta', 'io.github.537lab.campuskeep.beta'),
                                   ('stable', 'io.github.537lab.campuskeep.app')):
            with self.subTest(channel=channel), patch('app_channels.configured_channel', return_value=channel):
                self.assertEqual(ai.service(self.config), namespace + suffix)
                self.assertNotEqual(ai.service(dict(self.config, base_url='https://other.invalid/v1')), namespace + suffix)

    def test_migrated_present_status_does_not_claim_beta_key_without_reading_it(self):
        before = copy.deepcopy(self.wb.store.setting(ai.SETTINGS_KEY))
        with patch('app_channels.configured_channel', return_value='beta'):
            snapshot = self.ai.snapshot()
        self.assertEqual(snapshot['credential_status'], 'not_checked')
        self.assertEqual(snapshot['connection']['status'], 'untested')
        self.assertEqual(self.wb.store.setting(ai.SETTINGS_KEY), before)
        with patch('app_channels.configured_channel', return_value=None):
            self.assertEqual(self.ai.snapshot()['credential_status'], 'present')

    def test_explicit_save_binds_only_beta_key_and_survives_reopen(self):
        with patch('app_channels.configured_channel', return_value='beta'), \
             patch('keychain_setup.save') as save, \
             patch('keychain_setup.inspect_credential', return_value={'status': 'present'}):
            body = dict(action='ai_settings', enabled=True, provider='compatible',
                        base_url=self.config['base_url'], model='synthetic-model', api_key='synthetic-secret')
            result = self.ai.save(body)
            save.assert_called_once_with('synthetic-secret', ai.service(self.config))
            self.assertEqual(result['ai_settings']['credential_status'], 'present')
            self.assertEqual(ai.Organizer(self.wb).snapshot()['credential_status'], 'present')
            self.assertNotIn('synthetic-secret', json.dumps(self.wb.store.setting(ai.SETTINGS_KEY)))
            self.assertNotIn('_credential_service', result['ai_settings'])
        with patch('app_channels.configured_channel', return_value='stable'):
            self.assertEqual(self.ai.snapshot()['credential_status'], 'not_checked')

    def test_saving_other_preferences_cannot_upgrade_copied_present_status(self):
        with patch('app_channels.configured_channel', return_value='beta'):
            answer = self.ai.save(dict(action='ai_settings', enabled=False, provider='compatible',
                                       base_url=self.config['base_url'], model='synthetic-model'))
            self.assertEqual(answer['ai_settings']['credential_status'], 'not_checked')
            self.assertEqual(self.ai.snapshot()['credential_status'], 'not_checked')


NODE = os.environ.get('NODE_BINARY') or shutil.which('node')


@unittest.skipUnless(NODE, 'Node.js required for actual UI function evaluation')
class AttachmentUI(unittest.TestCase):
    def evaluate(self, state, expression):
        harness = '''
const fs=require('fs'),vm=require('vm');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const source=fs.readFileSync(process.argv[1],'utf8');
const ctx={S:input.state, aiSelectedPdfs:new Map(), aiBusyKey:'',
 fileEntries:()=>input.state.local_files.entries,
 E:x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;')};
vm.createContext(ctx);
vm.runInContext(source.slice(source.indexOf('  function scopeOf('), source.indexOf('  function cleanCourseCode(')),ctx);
vm.runInContext(source.slice(source.indexOf('  function aiPDFCandidates('), source.indexOf('  function renderAiPanelHtml(')),ctx);
console.log(JSON.stringify(vm.runInContext(input.expression,ctx)));
'''
        result = subprocess.run([NODE, '-e', harness, str(REPO/'src/web/app.js')],
                                input=json.dumps(dict(state=state, expression=expression)),
                                text=True, capture_output=True, check=True)
        return json.loads(result.stdout)

    def fixture(self):
        base = dict(key='a'*64, scope='course_1', file_id='11', version='f'*64,
                    name='Requirements.pdf', course='SYN101', folder_path='Week 1 / Lab',
                    status='AVAILABLE')
        task = dict(key='course_1/assignments/3', kind='canvas', local_files={'entries': [base]})
        rows = [dict(base, key='b'*64), dict(base, key='c'*64, file_id='12'),
                dict(base, key='d'*64, version='e'*64, status='MISSING_LOCAL'),
                dict(base, key='e'*64, scope='course_2', file_id='13')]
        return {'local_files': {'entries': rows}, 'fixture_task': task}

    def test_identity_aliases_merge_but_same_names_ids_and_versions_remain_separate(self):
        rows = self.evaluate(self.fixture(), 'aiPDFCandidates(S.fixture_task)')
        self.assertEqual(len(rows), 3)
        merged = next(r for r in rows if r['file_id']=='11' and r['version']=='f'*64)
        self.assertEqual(merged['origins'], ['作业正文', '课程资料库'])
        self.assertTrue(merged['linked'])
        self.assertEqual(merged['key'], 'a'*64)
        self.assertTrue(any(r['file_id']=='12' for r in rows))
        self.assertTrue(any(r['version']=='e'*64 for r in rows))
        self.assertFalse(any(r['scope']=='course_2' for r in rows))

    def test_choice_labels_disambiguate_course_folder_file_and_missing_cache(self):
        text = self.evaluate(self.fixture(), 'aiSources(S.fixture_task)')
        for expected in ('SYN101', 'Week 1 / Lab', '文件编号 11', '文件编号 12',
                         '关联：作业正文、课程资料库', '缓存文件已丢失'):
            self.assertIn(expected, text)
        self.assertEqual(text.count('data-ai-pdf='), 3)
        self.assertEqual(text.count('disabled'), 1)

    def test_copy_and_edited_mock_result_keep_simulation_label_and_exact_quote(self):
        state={'fixture_task': dict(kind='canvas', ai_summary=dict(provider='mock',
                result={'summary':[{'text':'完成报告','quote':'Submit report.pdf.', 'evidence_label':'Requirements.pdf · 第 2 页'}], 'uncertain':[]}))}
        text = self.evaluate(state, 'aiCopyText(S.fixture_task)')
        self.assertTrue(text.startswith('Mock 演示 · 本机模拟'))
        self.assertIn('Submit report.pdf.', text)
        self.assertIn('第 2 页', text)
        state['fixture_task']['ai_summary']['edited_text']='My personal rewrite'
        self.assertTrue(self.evaluate(state, 'aiCopyText(S.fixture_task)').startswith('Mock 演示 · 本机模拟'))


class AttachmentRead(unittest.TestCase):
    def test_same_catalog_identity_cannot_be_read_twice_through_different_keys(self):
        try:
            import pypdf
        except ImportError:
            self.skipTest('pypdf needed for actual text extraction')
        from test_rc531_ai import synthetic_pdf, catalog_for
        fake = catalog_for(synthetic_pdf(['Submit report.pdf.']))
        original = dict(fake.entries[0], file_id='11', version='f'*64)
        fake.entries = [original, dict(original, key='b'*64)]
        item=dict(key='course_1/assignments/3',kind='assignments',
                  source={'title':'Lab','body':'Read requirements.'}, source_hash='c'*64)
        with patch.object(ai_pdf, 'Catalog', fake), self.assertRaisesRegex(ValueError, '^ai_pdf_selection_invalid$'):
            ai_pdf.enrich(item, '/synthetic', 'https://canvas.example.invalid',
                          [{'key':'a'*64}, {'key':'b'*64}])


if __name__ == '__main__':
    unittest.main()
