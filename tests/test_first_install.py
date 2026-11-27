"""First installation can be configured in App without shell commands or reads."""
import json,os,sys,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import channel_credentials as connection
from workbench_store import Store
from desktop_sync import DesktopSync

class FirstInstall(unittest.TestCase):
 def test_fresh_channel_setup_persists_and_restart_enables_manual_sync(self):
  with tempfile.TemporaryDirectory() as tmp:
   private=Path(tmp);root=private/'data';root.mkdir()
   config={'app_channel':'beta','canvas_url':'https://canvas.example.invalid','data_root':str(root),'rc2_desktop':False,'rc_offline':True}
   path=private/'config.json';path.write_text(json.dumps(config));wb=SimpleNamespace(root=root,lock=threading.RLock(),store=Store(root));desktop=DesktopSync(wb)
   with patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(path)}),patch('keychain_setup.read',side_effect=AssertionError('secret access')),patch('urllib.request.urlopen',side_effect=AssertionError('network')):
    result=connection.setup(wb,desktop,{'action':'setup_canvas','origin':'https://canvas.cityu.edu.hk','confirm':True})
   self.assertEqual(result['network_requests'],0);self.assertTrue(desktop.configured)
   self.assertEqual(DesktopSync(wb).config['canvas_url'],'https://canvas.cityu.edu.hk')
   self.assertEqual(json.loads(path.read_text())['data_root'],str(root));self.assertEqual(path.stat().st_mode&0o777,0o600)
 def test_setup_refuses_to_repoint_an_existing_workspace(self):
  with tempfile.TemporaryDirectory() as tmp:
   private=Path(tmp);root=private/'data';root.mkdir();config={'app_channel':'beta','canvas_url':'https://canvas.invalid','rc2_desktop':True};(private/'config.json').write_text(json.dumps(config));wb=SimpleNamespace(root=root,lock=threading.RLock(),store=Store(root));desktop=DesktopSync(wb)
   with patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(private/'config.json')}):
    with self.assertRaisesRegex(ValueError,'existing_workspace'):connection.setup(wb,desktop,{'action':'setup_canvas','origin':'https://other.invalid','confirm':True})
   self.assertEqual(json.loads((private/'config.json').read_text()),config)
 def test_invalid_origin_or_missing_consent_has_no_side_effects(self):
  with tempfile.TemporaryDirectory() as tmp:
   private=Path(tmp);root=private/'data';root.mkdir();config={'app_channel':'beta','canvas_url':'https://canvas.example.invalid','rc2_desktop':False};(private/'config.json').write_text(json.dumps(config));wb=SimpleNamespace(root=root,lock=threading.RLock(),store=Store(root));desktop=DesktopSync(wb)
   with patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(private/'config.json')}):
    for origin in ('http://canvas.invalid','https://user:pass@canvas.invalid','https://canvas.invalid/path','https://canvas.invalid?token=synthetic','https://canvas.invalid#fragment','https://canvas.invalid:bad'):
     with self.subTest(origin=origin),self.assertRaises(ValueError):connection.setup(wb,desktop,{'action':'setup_canvas','origin':origin,'confirm':True})
    with self.assertRaises(ValueError):connection.setup(wb,desktop,{'action':'setup_canvas','origin':'https://canvas.invalid'})
   self.assertEqual(json.loads((private/'config.json').read_text()),config)
if __name__=='__main__':unittest.main()
