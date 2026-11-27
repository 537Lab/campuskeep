"""Local channel isolation, future-schema refusal and foreground scheduling races."""
import json
import http.server
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
import re
import urllib.request
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from app_channels import channel_root
from settings import canvas_token_service
from daily_driver import DailyDriver
from workbench_store import Store


class Foundation(unittest.TestCase):
    def test_all_declared_page_scripts_are_served_with_their_real_bytes(self):
        from workbench_server import Handler
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.wb=object();server.no_background=True
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base='http://127.0.0.1:'+str(server.server_port)
        try:
            with opener.open(base+'/',timeout=5) as response:html=response.read().decode()
            scripts=re.findall(r'<script src="([^"]+)"',html)
            self.assertTrue(scripts)
            for asset in scripts:
                with self.subTest(asset=asset),opener.open(base+asset,timeout=5) as response:
                    self.assertEqual(response.status,200)
                    relative=asset.split('?')[0].lstrip('/')
                    expected=Path(__file__).resolve().parents[1]/'src/web'/relative
                    self.assertEqual(response.read(),expected.read_bytes())
        finally:
            server.shutdown();server.server_close();thread.join(5)

    def test_channel_roots_and_credentials_are_distinct_and_legacy_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            config=Path(folder)/'config.json'
            for channel,service in ((None,'io.github.537lab.campuskeep.canvas-token'),
                                    ('beta','io.github.537lab.campuskeep.beta.canvas-token'),
                                    ('stable','io.github.537lab.campuskeep.app.canvas-token')):
                config.write_text(json.dumps({'app_channel':channel}))
                with patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(config)}):
                    self.assertEqual(canvas_token_service(),service)
            self.assertNotEqual(channel_root('beta',folder),channel_root('stable',folder))
            self.assertEqual(channel_root('beta',folder,'linux'),Path(folder)/'.local/share/CampusKeep/Beta')

    def test_newer_workbench_is_refused_before_store_ddl(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'workbench.sqlite3'
            with sqlite3.connect(path) as c:c.execute('PRAGMA user_version=2')
            with self.assertRaisesRegex(RuntimeError,'newer_version'):Store(folder)
            with sqlite3.connect(path) as c:
                self.assertEqual(c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),[])
                self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],2)

    def test_disable_serializes_with_tick_and_old_schedule_cannot_overwrite_it(self):
        with tempfile.TemporaryDirectory() as folder:
            wb=type('WB',(),{})();wb.root=Path(folder);wb.store=Store(folder);wb.lock=threading.RLock()
            entered=threading.Event();release=threading.Event();disabled=threading.Event();calls=[]
            class Desktop:
                def state(self):return {'status':'idle','course_scope':[1]}
                def start(self,body):
                    calls.append(body);entered.set()
                    if not release.wait(3):raise RuntimeError('test_timeout')
            class Idle:
                def state(self):return {'status':'idle'}
            driver=DailyDriver(wb,Desktop(),Idle(),Idle())
            driver.configure({'mode':'periodic','courses':[1],'interval':30,'consent':True})
            tick=threading.Thread(target=lambda:driver.tick(True));tick.start()
            self.assertTrue(entered.wait(3))
            def disable():
                driver.configure({'mode':'manual','interval':30});disabled.set()
            change=threading.Thread(target=disable);change.start()
            self.assertFalse(disabled.wait(.05))
            release.set();tick.join(3);change.join(3)
            self.assertTrue(disabled.is_set())
            self.assertEqual(driver.preferences()['mode'],'manual')
            self.assertEqual(driver.tick(True)['status'],'disabled')
            self.assertEqual(len(calls),1)


if __name__=='__main__':unittest.main()
