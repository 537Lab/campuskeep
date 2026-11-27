"""Actual request-handler assets, without a network listener or domain state."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from workbench_server import Handler

class NativeAssets(unittest.TestCase):
    def request(self,path):
        handler=Handler.__new__(Handler)
        handler.path=path
        handler.valid_host=lambda:True
        handler.server=SimpleNamespace(wb=SimpleNamespace())
        result=[]
        handler.reply=lambda *args:result.append(args)
        handler.do_GET()
        return result[0]
    def test_astra_assets_are_served_and_versioned_by_real_handler(self):
        for asset,kind in [('astra.js','javascript'),('astra.css','css')]:
            status,body,mime=self.request('/'+asset+'?v=fixture')
            self.assertEqual(status,200)
            self.assertEqual(body,(Path(__file__).resolve().parents[1]/'src/web'/asset).read_bytes())
            self.assertIn(kind,mime)
        status,body,mime=self.request('/')
        self.assertEqual(status,200)
        self.assertIn(b'/astra.js?v=',body)
        self.assertIn(b'/astra.css?v=',body)

    def test_ai_script_is_really_served_by_native_handler(self):
        status,body,mime=self.request('/ai.js?v=fixture')
        self.assertEqual(status,200)
        self.assertIn(b'function settingsAI()',body)
        self.assertIn('javascript',mime)
    def test_index_versions_ai_script_with_installed_bytes(self):
        status,body,mime=self.request('/')
        self.assertEqual(status,200)
        self.assertIn(b'/ai.js?v=',body)
        self.assertNotIn(b'/ai.js"',body)
