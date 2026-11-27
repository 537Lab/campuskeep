"""Product DOM in actual native lifecycle; only synthetic loopback state/save.
No user config/data, Canvas, model service, OS permission or delivery is accessed.
"""
import copy
import http.server
import json
import mimetypes
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

ROOT=Path(__file__).resolve().parents[1]

class SettingsDrafts(unittest.TestCase):
    def test_actual_product_dom_on_native_foreground_and_save(self):
        state={'token':'synthetic','application':{'channel':'beta','notifications':'disabled_for_channel'},
            'courses':[],'tasks':[],'news':[],'activities':[],'workspace_preferences':{'theme':'system'},
            'desktop_sync':{'status':'idle','origin':'https://canvas.invalid','course_catalog':[],
                'connection':{'status':'saved'}},'auto_sync':{'mode':'manual','courses':[],'interval':120},
            'ai_settings':{'enabled':False,'provider':'mock','model':'offline-extractive',
                'base_url':'https://api.openai.com/v1','connection':{}},'file_sync':{'status':'idle'},
            'file_download':{'status':'idle'}}
        actions=[];requests=[]
        class Fixture(http.server.BaseHTTPRequestHandler):
            def send(self,data,kind='application/json'):
                self.send_response(200);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                requests.append(self.path)
                if self.path=='/api/state':return self.send(json.dumps(copy.deepcopy(state)).encode())
                name='index.html' if self.path=='/' else self.path.lstrip('/')
                file=ROOT/'src/web'/name
                if file.parent!=ROOT/'src/web' or not file.is_file():self.send_error(404);return
                self.send(file.read_bytes(),mimetypes.guess_type(name)[0] or 'application/octet-stream')
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                # Never retain/log secret fields from synthetic form submission.
                actions.append(payload['action'])
                if self.path!='/api/action' or payload['action']!='ai_settings':self.send_error(400);return
                state['ai_settings'].update({k:payload[k] for k in ('enabled','provider','base_url','model')})
                self.send(b'{"ok":true}')
            def log_message(self,format,*args):pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Fixture)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp=Path(tmp);(tmp/'main.swift').write_bytes((ROOT/'tests/native_beta57_settings_drafts.swift').read_bytes())
                compiled=subprocess.run(['xcrun','swiftc','-module-cache-path',str(tmp/'modules'),
                    str(ROOT/'macos/DesktopHost.swift'),str(ROOT/'macos/NativeNotifications.swift'),
                    str(tmp/'main.swift'),'-o',str(tmp/'check')],text=True,capture_output=True)
                self.assertEqual(compiled.returncode,0,compiled.stderr)
                command=[str(tmp/'check'),str(server.server_port)]
                if os.environ.get('CAMPUSKEEP_DRAFT_SCREENSHOT'):command.append(os.environ['CAMPUSKEEP_DRAFT_SCREENSHOT'])
                run=subprocess.run(command,cwd=tmp,text=True,capture_output=True,timeout=50)
                self.assertEqual(run.returncode,0,run.stdout+run.stderr+'\nGET paths: '+repr(requests))
                self.assertNotIn('JS_ERROR',run.stdout)
                self.assertEqual(actions,['ai_settings'])
                print(run.stdout)
        finally:
            server.shutdown();server.server_close();thread.join(5)

if __name__=='__main__':unittest.main()
