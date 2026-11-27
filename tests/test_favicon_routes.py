import sys, unittest
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from workbench_server import Handler
class FaviconRoutes(unittest.TestCase):
 def request(self,path,valid=True):
  h=Handler.__new__(Handler);h.path=path;h.server=SimpleNamespace(wb=None);h.valid_host=lambda:valid;h.reply=lambda *args:args
  return Handler.do_GET(h)
 def test_actual_vector_and_png_routes(self):
  for path,mime in [('/favicon.svg','image/svg+xml'),('/favicon.png','image/png')]:
   code,body,kind=self.request(path);self.assertEqual(code,200);self.assertEqual(body,(ROOT/'src/web'/path[1:]).read_bytes());self.assertTrue(kind.startswith(mime))
 def test_foreign_host_and_arbitrary_asset_remain_rejected(self):
  self.assertEqual(self.request('/favicon.svg',False)[0],403)
  for path in ['/../macos/Assets/CampusKeep.svg','/macos/Assets/CampusKeep.svg','/favicon.svg/../../config.json','/favicon.ico']:
   self.assertEqual(self.request(path)[0],404)
 def test_html_contains_icon_and_versioned_real_ui(self):
  code,body,mime=self.request('/');self.assertEqual(code,200);self.assertIn(b'href="/favicon.svg"',body);self.assertIn(b'src="/favicon.svg"',body);self.assertIn(b'/app.js?v=',body);self.assertIn(b'/app.css?v=',body)
if __name__=='__main__':unittest.main()
