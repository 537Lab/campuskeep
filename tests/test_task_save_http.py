"""Actual HTTP Handler -> OFFLINE_RC wrapper -> real Store, synthetic root only.

The service runs in a child so rc_runtime.activate's permanent audit hooks cannot
escape this fixture. No project imports occur before its private config is set.
"""
import http.client
import json
import os
from pathlib import Path
import selectors
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid


SERVICE = r'''
import json, os, signal, sys
from pathlib import Path
source, private = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(source))
sys.argv = ['task-save-http-fixture', '--offline-rc', '--root', str(private/'data')]
import workbench_server as production
from rc_runtime import configure
wb = production.Workbench(private/'data', private/'recordings', str(private/'disabled-native'))
configure(wb)
original_export = wb.store.export_tasks
def export():
    if (private/'fail-export').exists():
        raise OSError('synthetic derived export unavailable')
    return original_export()
wb.store.export_tasks = export
server = production.http.server.ThreadingHTTPServer(('127.0.0.1', 0), production.Handler)
server.wb, server.no_background = wb, True
def stop(_signal, _frame):
    raise KeyboardInterrupt
signal.signal(signal.SIGTERM, stop)
print(json.dumps({'port':server.server_port, 'token':wb.token,
                  'offline':production.OFFLINE_RC,
                  'runtime_wrapper':wb.action.__module__ == 'rc_runtime'}), flush=True)
try:
    server.serve_forever(poll_interval=0.05)
except KeyboardInterrupt:
    pass
finally:
    wb.closed, wb.briefs.closed = True, True
    server.server_close()
'''


class TaskSaveHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='campuskeep-save-http-', dir='/private/tmp')
        cls.private = Path(cls.temp.name).resolve()
        (cls.private/'data').mkdir(mode=0o700)
        (cls.private/'recordings').mkdir(mode=0o700)
        config = cls.private/'config.json'
        config.write_text(json.dumps({'rc_offline':True,
            'data_root':str(cls.private/'data'), 'recordings_root':str(cls.private/'recordings'),
            'canvas_url':'https://canvas.example.invalid', 'timezone':'Asia/Shanghai',
            'cloud_adapter':{'type':'disabled'}}))
        config.chmod(0o600)
        # Explicit config is installed in the environment before settings or any
        # production module can import. No user config or credentials are needed.
        env = {name:value for name,value in os.environ.items()
               if name in ('PATH','LANG','LC_ALL','TMPDIR')}
        env.update(CAMPUSKEEP_CONFIG=str(config), PYTHONDONTWRITEBYTECODE='1')
        source = Path(__file__).resolve().parents[1]/'src'
        cls.process = subprocess.Popen([sys.executable, '-I', '-B', '-u', '-c', SERVICE,
                                        str(source), str(cls.private)],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, env=env)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(cls.process.stdout, selectors.EVENT_READ)
                if not selector.select(15):
                    raise RuntimeError('isolated HTTP service startup timed out')
                line = cls.process.stdout.readline()
            if not line:
                raise RuntimeError('isolated HTTP service exited: '+cls.process.stderr.read())
            cls.ready = json.loads(line)
            if not cls.ready['offline'] or not cls.ready['runtime_wrapper']:
                raise RuntimeError('fixture did not enter production OFFLINE_RC wrapper')
            cls.port = cls.ready['port']
        except BaseException:
            cls.process.terminate()
            cls.process.communicate(timeout=5)
            cls.temp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        _stdout, stderr = cls.process.communicate(timeout=5)
        code = cls.process.returncode
        cls.temp.cleanup()
        if code != 0 or stderr:
            raise AssertionError('isolated service cleanup failed: '+str(code)+' '+stderr)

    def request(self, body=None, *, path='/api/action', headers=None):
        values = {'Origin':'http://127.0.0.1:'+str(self.port),
                  'X-Canvas-Study-Token':self.ready['token'], 'Content-Type':'application/json'}
        values.update(headers or {})
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            connection.request('POST' if body is not None else 'GET', path,
                               json.dumps(body).encode() if body is not None else None,
                               values)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def setUp(self):
        code, result = self.request({'action':'add_task', 'title':'Synthetic HTTP plan',
                                     'note':'before'})
        self.assertEqual(code, 200, result)
        self.key = result['key']

    def state(self):
        code, state = self.request(path='/api/state')
        self.assertEqual(code, 200, state)
        return state

    def save(self, note='after'):
        task = next(t for t in self.state()['tasks'] if t['key'] == self.key)
        return {'action':'task', 'key':self.key, 'patch':{'note':note},
                'operation_id':uuid.uuid4().hex, 'expected_revision':task['personal_revision']}

    def status_body(self, body):
        return {name:body[name] for name in ('key','operation_id')} | {'action':'task_save_status'}

    def database(self):
        with sqlite3.connect('file:'+str(self.private/'data/workbench.sqlite3')+'?mode=ro', uri=True) as db:
            return list(db.iterdump())

    def event_count(self):
        with sqlite3.connect('file:'+str(self.private/'data/workbench.sqlite3')+'?mode=ro', uri=True) as db:
            return db.execute('select count(*) from events').fetchone()[0]

    def test_normal_save_and_status_cross_actual_offline_wrapper(self):
        body = self.save()
        before = self.database()
        code, unknown = self.request(self.status_body(body))
        self.assertEqual((code, unknown['status']), (200, 'unknown'))
        self.assertEqual(self.database(), before)
        code, committed = self.request(body)
        self.assertEqual((code, committed['status']), (200, 'committed'))
        self.assertEqual(self.request(self.status_body(body)), (200, committed))
        self.assertNotIn('note', committed)
        task = next(t for t in self.state()['tasks'] if t['key'] == self.key)
        self.assertEqual((task['note'], task['personal_revision']), ('after', committed['personal_revision']))
        self.assertTrue(self.ready['offline'])
        self.assertTrue(self.ready['runtime_wrapper'])

    def test_status_and_save_keep_host_origin_and_token_boundaries(self):
        body = self.save()
        for operation in (body, self.status_body(body)):
            for headers in ({'Origin':'https://foreign.example.invalid'},
                            {'X-Canvas-Study-Token':'synthetic-wrong-token'},
                            {'Host':'foreign.example.invalid'}):
                with self.subTest(action=operation['action'], headers=headers):
                    before = self.database()
                    code, result = self.request(operation, headers=headers)
                    self.assertEqual(code, 403, result)
                    self.assertEqual(self.database(), before)
        code, result = self.request({}, path='/api/integration-settings')
        self.assertEqual((code, result['error']), (403, 'rc_offline_operation_disabled'))

    def test_socket_reply_loss_is_queryable_and_same_operation_replay_keeps_undo(self):
        body = self.save('committed without client reply')
        initial = self.event_count()
        payload = json.dumps(body).encode()
        host = '127.0.0.1:'+str(self.port)
        headers = ('POST /api/action HTTP/1.1\r\nHost: '+host+'\r\nOrigin: http://'+host+
                   '\r\nX-Canvas-Study-Token: '+self.ready['token']+
                   '\r\nContent-Type: application/json\r\nContent-Length: '+str(len(payload))+
                   '\r\nConnection: close\r\n\r\n').encode()
        with socket.create_connection(('127.0.0.1',self.port), timeout=5) as connection:
            connection.sendall(headers+payload)
            connection.shutdown(socket.SHUT_WR)
            # No response bytes are read: the first receipt is deliberately lost.
        deadline = time.monotonic()+5
        while True:
            code, receipt = self.request(self.status_body(body))
            self.assertEqual(code, 200, receipt)
            if receipt['status'] == 'committed':
                break
            self.assertLess(time.monotonic(), deadline, 'sent request did not commit')
            time.sleep(0.01)
        self.assertEqual(self.event_count(), initial+1)
        self.assertEqual(self.request(body), (200, receipt))
        self.assertEqual(self.event_count(), initial+1)
        code, undone = self.request({'action':'undo_tasks', 'id':receipt['undo_id']})
        self.assertEqual(code, 200, undone)
        task = next(t for t in self.state()['tasks'] if t['key'] == self.key)
        self.assertEqual(task['note'], 'before')

    def test_cas_operation_conflict_and_export_failure_use_real_handler(self):
        first, stale = self.save('first'), self.save('stale second writer')
        code, committed = self.request(first)
        self.assertEqual(code, 200, committed)
        code, conflict = self.request(stale)
        self.assertEqual((code, conflict['error']), (400, 'task_revision_conflict'))
        forged = dict(first, patch={'note':'same id different content'})
        code, conflict = self.request(forged)
        self.assertEqual((code, conflict['error']), (400, 'task_operation_conflict'))
        code, unknown = self.request(self.status_body(stale))
        self.assertEqual((code, unknown['status']), (200, 'unknown'))
        final = self.save('committed despite failed derived export')
        flag = self.private/'fail-export'
        flag.touch(mode=0o600)
        try:
            code, warning = self.request(final)
        finally:
            flag.unlink()
        self.assertEqual((code, warning['status'], warning['warning']),
                         (200, 'committed', 'task_export_pending'))
        self.assertEqual(self.request(self.status_body(final)),
                         (200, {k:v for k,v in warning.items() if k != 'warning'}))
        task = next(t for t in self.state()['tasks'] if t['key'] == self.key)
        self.assertEqual(task['note'], final['patch']['note'])


if __name__ == '__main__':
    unittest.main()
