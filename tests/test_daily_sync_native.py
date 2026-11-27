"""Real Mac host/product DOM, synthetic local observations; no real Canvas/OS consent."""
import copy
import datetime as dt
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

class NativeSync(unittest.TestCase):
    def test_native_freshness_failure_draft_and_wake_handler(self):
        stale=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=1)).isoformat()
        task=dict(key='course_1/assignments/1',kind='canvas',scope='course_1',course='DEMO1001',title='Synthetic report / 合成作业',status='todo',inbox_group='needs',action_class='actionable',home_visible=True,source='https://canvas.invalid/courses/1/assignments/1',source_verified=True,source_due_at='2026-12-01T15:59:00Z',canvas_status=dict(state='unsubmitted',label='待核对 · 上次未提交',current=False,observed_at=stale),work_entry=dict(original_text='Submit one PDF report. Include methods and results.',submission=dict(submission_types=['online_upload'])))
        state=dict(token='synthetic',application=dict(channel='beta',notifications='disabled_for_channel'),courses=[dict(scope='course_1',course='DEMO1001',code='DEMO1001',course_name='Synthetic study course')],tasks=[task],activities=[],recent_changes=[],changes_status='available',local_files=dict(entries=[],folders=[]),workspace_preferences=dict(theme='light'),desktop_sync=dict(status='success',origin='https://canvas.invalid',course_scope=[1],course_catalog=[dict(id=1,code='DEMO1001'),dict(id=2,code='DEMO1002')],last_live_success_at=stale,connection=dict(status='saved')),auto_sync=dict(mode='manual',courses=[],interval=120),ai_settings=dict(enabled=False),file_sync=dict(status='idle'),file_download=dict(status='idle'))
        mutations=[]
        class Fixture(http.server.BaseHTTPRequestHandler):
            def send(self, data, kind='application/json'):
                self.send_response(200);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                if self.path=='/api/state':return self.send(json.dumps(copy.deepcopy(state)).encode())
                name='index.html' if self.path=='/' else self.path.lstrip('/')
                file=ROOT/'src/web'/name
                if file.parent!=ROOT/'src/web' or not file.is_file():self.send_error(404);return
                self.send(file.read_bytes(),mimetypes.guess_type(name)[0] or 'application/octet-stream')
            def do_POST(self):
                if self.path=='/qa/advance':
                    sub=task['canvas_status'];sub.update(state='submitted',label='已提交',received=True,resolved=True,current=True,observed_at=dt.datetime.now(dt.timezone.utc).isoformat());state['desktop_sync'].update(status='success',finished_at=sub['observed_at'],last_live_success_at=sub['observed_at'])
                elif self.path=='/qa/fail':
                    state['desktop_sync'].update(status='failed',finished_at=dt.datetime.now(dt.timezone.utc).isoformat())
                    task['canvas_status']['current']=False
                else:mutations.append(self.path);self.send_error(403);return
                self.send(b'{"ok":true}')
            def log_message(self,format,*args):pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Fixture)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix='campuskeep-native-sync-') as tmp:
                tmp=Path(tmp);(tmp/'main.swift').write_bytes((ROOT/'tests/native_daily_sync.swift').read_bytes())
                compiled=subprocess.run(['xcrun','swiftc','-module-cache-path',str(tmp/'modules'),str(ROOT/'macos/DesktopHost.swift'),str(ROOT/'macos/NativeNotifications.swift'),str(tmp/'main.swift'),'-o',str(tmp/'check')],text=True,capture_output=True)
                self.assertEqual(compiled.returncode,0,compiled.stderr)
                args=[str(tmp/'check'),str(server.server_port)]
                if os.environ.get('CAMPUSKEEP_SYNC_SCREENSHOTS'):args.append(os.environ['CAMPUSKEEP_SYNC_SCREENSHOTS'])
                run=subprocess.run(args,cwd=tmp,text=True,capture_output=True,timeout=45)
                self.assertEqual(run.returncode,0,run.stdout+run.stderr)
                self.assertNotIn('JS_ERROR',run.stdout);self.assertFalse(mutations)
                print(run.stdout)
        finally:server.shutdown();server.server_close();thread.join(5)

if __name__=='__main__':unittest.main()
