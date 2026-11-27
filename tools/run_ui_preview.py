#!/usr/bin/env python3
"""Foreground synthetic preview only; no daemon, installed service or integrations."""
import argparse
import http.server
import json
from pathlib import Path
import secrets
import signal
import sys
import tempfile
import threading
import urllib.parse
import webbrowser


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=18584)
    parser.add_argument('--open-browser',action='store_true',help='Explicitly open the synthetic local preview')
    args=parser.parse_args()
    if args.port in (18473,18474) or not 1024<=args.port<=65535:parser.error('Choose an unprivileged preview port distinct from 18473/18474')
    repo=Path(__file__).resolve().parents[1]
    # A packaged source command lives in tools; no path or configuration can be selected in browser.
    sys.path.insert(0,str(repo/'tests'))
    from u2_preview_fixture import U2PreviewFixture as PreviewFixture
    with tempfile.TemporaryDirectory(prefix='campuskeep-ui-preview-',dir='/private/tmp') as temporary:
        fixture=PreviewFixture(repo,temporary)
        fixture_lock=threading.RLock()
        class Handler(http.server.BaseHTTPRequestHandler):
            def setup(self):
                self.request.settimeout(3)
                super().setup()
            def invoke(self,function,*args):
                # Only fixture execution is serialized; idle sockets/body reads never hold this lock.
                with fixture_lock:return function(*args)
            def log_message(self,*_):pass
            def reply(self,status,value,mime='application/json; charset=utf-8'):
                raw=value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False).encode()
                self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'");self.end_headers()
                try:self.wfile.write(raw)
                except (BrokenPipeError,ConnectionResetError):pass
            def host(self):return self.headers.get('Host') in ('127.0.0.1:'+str(args.port),'localhost:'+str(args.port))
            def do_GET(self):
                if not self.host():return self.reply(403,{'error':'invalid_host'})
                path=urllib.parse.urlsplit(self.path).path
                assets={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/command-palette.js':('command-palette.js','text/javascript; charset=utf-8'),'/app.css':('app.css','text/css; charset=utf-8'),'/favicon.svg':('favicon.svg','image/svg+xml'),'/favicon.png':('favicon.png','image/png')}
                if path in assets:
                    name,mime=assets[path];raw=(repo/'src/web'/name).read_bytes()
                    if path=='/':raw=raw.replace(b'<main id="main-content">',('<main id="main-content"><p class="preview-demo-note" role="status">演示数据 · 固定虚构课程样例；不会连接真实账户、调用模型或执行系统操作。</p>').encode())
                    return self.reply(200,raw,mime)
                if path=='/api/state':return self.reply(200,self.invoke(fixture.state))
                if path=='/api/settings':return self.reply(200,self.invoke(fixture.settings))
                if path=='/api/preferences':return self.reply(200,self.invoke(fixture.preferences))
                if path=='/api/integration-settings':return self.reply(200,self.invoke(fixture.integrations.snapshot))
                if path.startswith('/docs/'):
                    from module_registry import documentation_page
                    page=documentation_page(path[len('/docs/'):],repo)
                    return self.reply(200,page,'text/html; charset=utf-8') if page else self.reply(404,{'error':'not_found'})
                return self.reply(404,{'error':'preview_route_not_allowed'})
            def do_POST(self):
                if not self.host() or self.headers.get('Origin')!='http://'+self.headers['Host'] or not secrets.compare_digest(self.headers.get('X-Canvas-Study-Token',''),fixture.token):return self.reply(403,{'error':'request_not_from_preview'})
                try:
                    size=int(self.headers.get('Content-Length','0'))
                    if not 2<=size<=16384 or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('preview_invalid_request')
                    raw=self.rfile.read(size)
                    if len(raw)!=size:raise ValueError('preview_incomplete_body')
                    payload=json.loads(raw)
                    functions={'/api/action':fixture.action,'/api/integration-settings':fixture.integrations.save,'/api/integration-credential':fixture.credential,'/api/preferences':fixture.preferences,'/api/announcement-organize-preview':fixture.organize}
                    if self.path not in functions:raise ValueError('preview_action_not_allowed')
                    return self.reply(200,self.invoke(functions[self.path],payload))
                except (ValueError,OSError,KeyError,TypeError):return self.reply(400,{'error':'preview_operation_unavailable'})
        # Threaded connections prevent browser preconnects from blocking HTTP acceptance.
        # Fixture-scoped mocking remains serialized by invoke(), after bounded body reads.
        server=http.server.ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
        url='http://127.0.0.1:'+str(args.port)+'/?ux=preview#news'
        print('Synthetic preview only; Keychain/file opening mocked, providers disabled. Ctrl-C stops and removes all temporary data.',flush=True)
        print(url,flush=True)
        if args.open_browser:webbrowser.open(url)
        def stop(_signal,_frame):raise KeyboardInterrupt
        signal.signal(signal.SIGTERM,stop)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:server.server_close()
if __name__=='__main__':main()
