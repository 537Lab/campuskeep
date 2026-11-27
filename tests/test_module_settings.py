import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from module_registry import MODULES, STATUS_LABELS, settings_snapshot, regular_file_status, documentation_page
from workbench_server import Workbench, Handler


class ModuleSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/private/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / 'config.json'
        self.translation = self.root / 'translation_config.json'
        self.binary = self.root / 'helper'

    def snapshot(self):
        return settings_snapshot(self.config, self.translation, self.binary)

    def test_registry_has_only_implemented_modules_and_complete_fields(self):
        self.assertEqual(len(MODULES), 9)
        self.assertEqual(len({m['id'] for m in MODULES}), 9)
        for m in MODULES:
            self.assertTrue((ROOT / m['source']).is_file(), m['id'])
            for field in ('name', 'purpose', 'effects', 'setup', 'heading', 'anchor'):
                self.assertTrue(m[field], (m['id'], field))

    def test_missing_and_present_files_are_not_enabled_or_verified(self):
        rows = {m['id']: m for m in self.snapshot()['modules']}
        self.assertEqual(rows['canvas']['status'], 'NOT_CONFIGURED')
        self.assertEqual(rows['reminders']['status'], 'NOT_INSTALLED')
        self.assertEqual(rows['schedule']['status'], 'UNKNOWN')
        self.config.write_text('not JSON: SECRET-CANARY-42')
        self.translation.write_text('{"key":"SECRET-CANARY-42","enabled":true}')
        self.binary.write_text('old, nonexecutable helper')
        rows = {m['id']: m for m in self.snapshot()['modules']}
        self.assertEqual(rows['canvas']['status'], 'FILE_PRESENT')
        self.assertEqual(rows['ai']['status'], 'FILE_PRESENT')
        self.assertEqual(rows['reminders']['status'], 'HELPER_PRESENT')
        self.assertTrue(all(m['enabled'] == m['runtime'] == 'UNKNOWN' for m in rows.values()))

    def test_snapshot_reads_no_contents_credentials_services_or_status_cache(self):
        for p in (self.config, self.translation, self.binary):
            p.write_text('SECRET-CANARY-42')
        with patch('builtins.open', side_effect=AssertionError('no content read')), \
             patch('pathlib.Path.read_text', side_effect=AssertionError('no content read')), \
             patch('pathlib.Path.read_bytes', side_effect=AssertionError('no content read')), \
             patch('subprocess.run', side_effect=AssertionError('no process')), \
             patch('urllib.request.urlopen', side_effect=AssertionError('no network')):
            result = self.snapshot()
        serialized = json.dumps(result)
        self.assertNotIn('SECRET-CANARY-42', serialized)
        self.assertNotIn(str(self.root), serialized)
        self.assertTrue(result['read_only'])
        self.assertTrue(all(m['status'] in STATUS_LABELS for m in result['modules']))

    def test_symlink_hardlink_directory_fifo_rejected_without_open(self):
        target = self.root / 'target';target.write_text('secret')
        aliases = [self.root / 'symlink', self.root / 'hardlink', self.root / 'directory', self.root / 'fifo']
        aliases[0].symlink_to(target);os.link(target, aliases[1]);aliases[2].mkdir();os.mkfifo(aliases[3])
        for p in aliases:
            self.assertEqual(regular_file_status(p), 'UNKNOWN', str(p))
        self.assertEqual(regular_file_status(target), 'UNKNOWN')

    def test_symlink_parent_is_not_followed_even_when_child_missing(self):
        real = self.root / 'real';real.mkdir();(real / 'config.json').write_text('secret')
        alias = self.root / 'alias';alias.symlink_to(real, target_is_directory=True)
        self.assertEqual(regular_file_status(alias / 'config.json'), 'UNKNOWN')
        self.assertEqual(regular_file_status(alias / 'missing'), 'UNKNOWN')

    def test_permission_errors_remain_unknown_and_are_not_exposed(self):
        with patch('pathlib.Path.lstat', side_effect=PermissionError('PRIVATE-ERROR')):
            result = self.snapshot()
        self.assertTrue(all(m['status'] == 'UNKNOWN' for m in result['modules']))
        self.assertNotIn('PRIVATE-ERROR', json.dumps(result))

    def test_docs_paths_anchors_source_and_local_links(self):
        setup = (ROOT / 'docs/setup.md').read_text()
        html = documentation_page('setup', ROOT).decode()
        for row in self.snapshot()['modules']:
            path, anchor = row['docs_path'].split('#')
            self.assertTrue((ROOT / path).is_file())
            self.assertIn('<a id="' + anchor + '"></a>', setup)
            self.assertIn('id="' + anchor + '"', html)
            self.assertEqual(row['docs_url'], '/docs/setup#' + anchor)
        index = documentation_page('modules', ROOT).decode()
        self.assertIn('href="/docs/setup#canvas"', index)
        self.assertIn('href="/docs/privacy"', index)
        for key in ('setup', 'modules', 'features', 'privacy'):
            self.assertIsInstance(documentation_page(key, ROOT), bytes)

    def test_docs_resolve_from_source_and_installed_layout(self):
        import shutil
        from module_registry import DOCUMENTS
        for relative in DOCUMENTS.values():
            destination = self.root / 'app' / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, destination)
        self.assertEqual(documentation_page('modules', ROOT / 'src'), documentation_page('modules', self.root / 'app'))

    def test_installer_bundles_only_public_settings_guides(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('settings_install', ROOT / 'install.py')
        installer = importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)
        base = self.root / 'installation'
        installer.install(base, 'https://canvas.example.edu', register_jobs=False)
        self.assertEqual({p.name for p in (base / 'app/docs').iterdir()}, {'setup.md','modules.md','features-and-dependencies.md','privacy.md'})
        self.assertIn('href="/docs/setup#canvas"', documentation_page('modules', base / 'app').decode())

    def test_docs_allowlist_and_html_escape(self):
        for key in ('../config.json', 'config', 'setup/../../config.json', '/etc/passwd', 'migration/project-state.json'):
            self.assertIsNone(documentation_page(key, ROOT))
        with patch('pathlib.Path.read_text', return_value='<script>SECRET</script> [bad](javascript:alert(1))'):
            value = documentation_page('setup', ROOT).decode()
        self.assertNotIn('<script>', value)
        self.assertNotIn('href="javascript:', value)

    def test_settings_workbench_path_bypasses_store_catalog_bridge_and_worker(self):
        wb = Workbench.__new__(Workbench)
        wb.token = "synthetic-csrf-nonce"
        wb.briefs = SimpleNamespace(config=self.translation)
        wb.bridge = SimpleNamespace(binary=self.binary)
        wb.integrations = SimpleNamespace(snapshot=lambda: {'connection_status':'UNVERIFIED'})
        with patch('workbench_server.config_path', return_value=self.config), \
             patch.object(Workbench, 'overview', side_effect=AssertionError('no data overview')), \
             patch.object(Workbench, 'recordings_snapshot', side_effect=AssertionError('no recording scan')), \
             patch('workbench_server.ui_preferences.snapshot', return_value={'status':'DEFAULT'}):
            self.assertEqual(wb.settings_overview(), self.snapshot() | {'read_only':False, 'module_catalog_read_only':True, 'integration_configuration_writable':True, 'preferences':{'status':'DEFAULT'}, 'token':'synthetic-csrf-nonce', 'integrations':{'connection_status':'UNVERIFIED'}})

    def request(self, path, wb=None, valid=True):
        # Exercise the actual HTTP router without binding any socket.
        h = Handler.__new__(Handler)
        h.path = path;h.server = SimpleNamespace(wb=wb)
        h.valid_host = lambda: valid
        h.reply = lambda *args: args
        return Handler.do_GET(h)

    def test_actual_settings_http_route_bypasses_overview(self):
        wb = SimpleNamespace(settings_overview=self.snapshot, overview=lambda: self.fail('overview called'))
        code, value = self.request('/api/settings', wb)
        self.assertEqual(code, 200);self.assertEqual(value, self.snapshot())
        self.assertEqual(self.request('/api/settings', wb, valid=False)[0], 403)

    def test_actual_docs_routes_do_not_serve_arbitrary_files(self):
        for key in ('setup', 'modules', 'privacy', 'features'):
            result = self.request('/docs/' + key)
            self.assertEqual(result[0], 200)
            self.assertEqual(result[2], 'text/html; charset=utf-8')
        for path in ('/docs/../config.json', '/docs/migration/project-state.json', '/docs/setup/../../config.json'):
            self.assertEqual(self.request(path)[0], 404)


if __name__ == '__main__':
    unittest.main()
