"""Synthetic loopback HTTP adapter; actual disposable Store, never full LocalService.

No Canvas, provider, credentials or OS file-open is used. Only native focused QA.
"""
import copy
import http.server
import json
import mimetypes
import os
from pathlib import Path
import socket
import sys
import threading
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
KEY = 'course_4/assignments/1002'
FILE = 'native-exact-file'


def serve(root):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.umask(0o077)
    config = root / 'config.json'
    config.write_text(json.dumps({'data_root': str(root), 'canvas_url': 'https://canvas.invalid', 'offline_rc': True}))
    os.environ['CAMPUSKEEP_CONFIG'] = str(config)
    sys.path.insert(0, str(ROOT / 'src'))
    sys.path.insert(0, str(ROOT / 'tests'))
    # A safety assertion, not a networking implementation: external dispatch fails.
    connect = socket.socket.connect
    def local_connect(sock, address):
        if not isinstance(address, tuple) or address[0] not in ('127.0.0.1', '::1'):
            raise RuntimeError('external_transport_forbidden')
        return connect(sock, address)
    socket.socket.connect = local_connect
    from astra_fixture import AstraFixture

    class Fixture(AstraFixture):
        def __init__(self):
            self.lock = threading.RLock()
            self.state_gets = 0
            super().__init__(root)
            self.base['local_files']['entries'].extend([
                {'key': 'native-handout-' + str(i), 'file_id': str(9000+i), 'scope': 'course_4', 'course': 'ML204', 'name': 'Synthetic handout ' + str(i) + '.pdf', 'status': 'AVAILABLE'}
                for i in range(65)
            ] + [{'key': FILE, 'file_id': '9991', 'scope': 'course_4', 'course': 'ML204', 'name': 'Synthetic handout exact.pdf', 'status': 'NOT_DOWNLOADED', 'version': 'native-v1'}])
            self.before = self.source_facts()
        def source_facts(self):
            return [{k: copy.deepcopy(t.get(k)) for k in ('key', 'canvas_status', 'source_due_at', 'source_due', 'source_unlock_at', 'source_lock_at', 'deadline_authoritative')} for t in self.base['tasks']]
        def tasks(self):
            rows = super().tasks()
            prefs = self.store.setting('rc53_task_priorities', {})
            for t in rows:
                t['home_preference'] = prefs.get(t['key'], t.get('home_preference', 'auto'))
                if t['key'] == KEY:
                    t['local_files'] = {'entries': [copy.deepcopy(f) for f in self.base['local_files']['entries'] if f['key'] == FILE]}
            return rows
        def action(self, body):
            name = body.get('action')
            if name == 'task_home_priority':
                self.calls.append(copy.deepcopy(body))
                if body.get('key') not in {t['key'] for t in self.base['tasks']} or body.get('value') not in ('hidden', 'auto'):
                    raise ValueError('invalid_fixture_priority')
                prefs = self.store.setting('rc53_task_priorities', {})
                prefs[body['key']] = body['value']
                self.store.set_setting('rc53_task_priorities', prefs)
                return {'ok': True, 'test_adapter': True}
            if name == 'download_file':
                self.calls.append(copy.deepcopy(body))
                if body.get('key') != FILE or body.get('consent') is not True:
                    raise ValueError('exact_identity_and_consent_required')
                self.base['file_download'] = {'status': 'running', 'key': FILE, 'files': {}, 'message': 'Synthetic fetching'}
                def complete():
                    with self.lock:
                        next(f for f in self.base['local_files']['entries'] if f['key'] == FILE)['status'] = 'AVAILABLE'
                        self.base['file_download'] = {'status': 'success', 'key': FILE, 'files': {}, 'message': 'Synthetic complete'}
                timer = threading.Timer(0.8, complete)
                timer.daemon = True
                timer.start()
                return {'ok': True, 'test_adapter': True}
            return super().action(body)
        def receipt(self):
            return {'calls': self.calls, 'state_gets': self.state_gets, 'source_facts_unchanged': self.before == self.source_facts(), 'stored_note': self.store.task_states()[KEY].get('note'), 'download': self.base['file_download'], 'scope': 'Synthetic HTTP + existing Store; LocalService test adapter, no actual download/open'}

    fixture = Fixture()
    class Handler(http.server.BaseHTTPRequestHandler):
        def reply(self, code, value, kind='application/json'):
            data = json.dumps(value, ensure_ascii=False).encode() if kind == 'application/json' else value
            self.send_response(code)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:")
            self.end_headers()
            self.wfile.write(data)
        def do_GET(self):
            name = urlsplit(self.path).path
            with fixture.lock:
                if name == '/api/state':
                    fixture.state_gets += 1
                    return self.reply(200, fixture.state())
                if name == '/qa/receipt':
                    return self.reply(200, fixture.receipt())
            assets = ROOT / 'src/web'
            file = assets / ('index.html' if name == '/' else name.lstrip('/'))
            if file.parent != assets or not file.is_file():
                return self.reply(404, {'error': 'not_found'})
            self.reply(200, file.read_bytes(), mimetypes.guess_type(file)[0] or 'application/octet-stream')
        def do_POST(self):
            if self.path != '/api/action' or self.headers.get('X-Canvas-Study-Token') != fixture.base['token']:
                return self.reply(403, {'error': 'forbidden'})
            try:
                with fixture.lock:
                    result = fixture.action(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                    (root / 'fixture-receipt.json').write_text(json.dumps(fixture.receipt(), ensure_ascii=False, indent=2))
                    return self.reply(200, result)
            except ValueError as error:
                self.reply(409, {'error': str(error)})
        def log_message(self, format, *args):
            pass
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    print(json.dumps({'port': server.server_port, 'now': fixture.base['now']}), flush=True)
    server.serve_forever()


if __name__ == '__main__':
    serve(sys.argv[1])
