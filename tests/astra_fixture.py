"""Synthetic Astra acceptance fixture; actual Store/edit/bulk/undo paths.

No production config, credentials, transport or user database is accessed.
Source facts are the frozen Astra matrix, personal writes use a disposable copy
of the existing canonical schema. This module is test-only, never shipped UI.
"""
import copy
import http.server
import json
import mimetypes
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from action_priority import project
from assignment_workflow import actionable_requirements
from daily_driver import DailyDriver
from workbench_store import Store

class AstraFixture:
    def __init__(self,root):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        (self.root/'assistant_shared').mkdir(exist_ok=True)
        self.base=json.loads((ROOT/'tests/fixtures/astra/state-matrix.json').read_text(encoding="utf-8"))
        self.store=Store(self.root)
        self.calls=[]
        for t in self.base['tasks']:
            state={k:copy.deepcopy(t[k]) for k in ('note','personal_due','reminder_offset','reminder_custom') if k in t}
            if t.get('personal_progress_explicit') or t['status']!='todo':state['status']=t['status']
            self.store.save_state(t['key'],state,event='synthetic_seed')
        self.store.tasks=self.tasks
        self.daily=DailyDriver.__new__(DailyDriver)
        self.daily.wb=SimpleNamespace(store=self.store,root=self.root,lock=threading.RLock())

    def tasks(self):
        states=self.store.task_states();rows=copy.deepcopy(self.base['tasks'])
        for t in rows:
            local=states.get(t['key'],{})
            t['personal_revision']=self.store.personal_revision(states.get(t['key']))
            t.update(local)
            t['personal_progress_explicit']='status' in local
            t.update(project(t,self.base['now'],local))
            t['inbox_group']=t['task_view']['legacy_group']
            t['bucket']=t['inbox_group']
            e=t.get('work_entry') or {}
            e['actionable_requirements']=actionable_requirements(e.get('original_text',''))
            t['work_entry']=e
        return rows

    def state(self):
        s=copy.deepcopy(self.base);s['tasks']=self.tasks()
        s['undo_batch']=self.store.setting('rc5_undo',{})
        return s

    def action(self,body):
        self.calls.append(copy.deepcopy(body))
        action=body.get('action')
        if action=='task':
            if set(body.get('patch',{}))-{'status','note','personal_due','reminder_offset','reminder_custom'}:raise ValueError('source_write_forbidden')
            return self.daily.edit(body)
        if action=='task_save_status':return self.store.task_save_status(body.get('operation_id'),body.get('key'))
        if action=='bulk_tasks':return self.daily.bulk(body)
        if action=='undo_tasks':return self.daily.undo(body)
        if action in ('open_local_file','reveal_local_file'):return {'ok':True,'simulated':True}
        if action=='activity_read':return {'ok':True}
        if action=='prepare_canvas_access':return {'ok':True,'simulated':True}
        raise ValueError('fixture_external_action_forbidden')


def serve(root,legacy_assets=None):
    fixture=AstraFixture(root)
    class Handler(http.server.BaseHTTPRequestHandler):
        def reply(self,status,value,kind='application/json'):
            data=json.dumps(value,ensure_ascii=False).encode() if kind=='application/json' else value
            self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        def do_GET(self):
            name=urlsplit(self.path).path
            if name=='/api/state':return self.reply(200,copy.deepcopy(fixture.base) if legacy_assets else fixture.state())
            if name=='/qa/calls':return self.reply(200,fixture.calls)
            assets=Path(legacy_assets) if legacy_assets else ROOT/'src/web'
            file=assets/('index.html' if name=='/' else name.lstrip('/'))
            if file.parent!=assets or not file.is_file():return self.reply(404,{'error':'not_found'})
            return self.reply(200,file.read_bytes(),mimetypes.guess_type(file)[0] or 'application/octet-stream')
        def do_POST(self):
            if self.path!='/api/action':return self.reply(403,{'error':'forbidden'})
            if self.headers.get('X-Canvas-Study-Token')!=fixture.base['token']:return self.reply(403,{'error':'bad_token'})
            try:return self.reply(200,fixture.action(json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            except ValueError as e:return self.reply(409,{'error':str(e)})
        def log_message(self,format,*args):pass
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
    print(json.dumps({'port':server.server_port,'now':fixture.base['now'],'root':str(fixture.root)}),flush=True)
    server.serve_forever()

if __name__=='__main__':serve(sys.argv[1],sys.argv[2] if len(sys.argv)>2 else None)
