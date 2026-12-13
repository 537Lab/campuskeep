"""Offline native regressions with synthetic files and I/O boundaries."""
import contextlib
import hashlib
import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from windows import desktop_app


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.home = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.stack.enter_context(patch.dict(os.environ, {
            'HOME': str(self.home), 'USERPROFILE': str(self.home),
            'CFFIXED_USER_HOME': str(self.home), 'LOCALAPPDATA': str(self.home / 'local'),
            'CAMPUSKEEP_BASE_DIR': str(self.home / 'workspace'),
            'CAMPUSKEEP_CONFIG': str(self.home / 'config.json'),
            'CLANG_MODULE_CACHE_PATH': str(self.home / 'modules'),
            'SWIFT_MODULECACHE_PATH': str(self.home / 'modules'),
            'PYTHONDONTWRITEBYTECODE': '1',
        }))
        self.stack.enter_context(patch('socket.socket.connect', side_effect=AssertionError('network forbidden')))

    def identity(self, private):
        def digest(path):
            return hashlib.sha256(str(path.resolve()).encode()).hexdigest()
        return {'application': 'CampusKeep', 'protocol': 1,
                'root_identity': digest(private / 'data'),
                'config_identity': digest(private / 'config.json'), 'no_background': True}

    def probe(self, private, payload, final_url=None):
        (private / 'logs').mkdir(parents=True)
        (private / 'logs/runtime.json').write_text('{"port": 18555}', encoding='utf-8')
        response = Mock(status=200)
        response.read.return_value = json.dumps(payload).encode()
        response.geturl.return_value = final_url or 'http://127.0.0.1:18555/api/identity'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(desktop_app.urllib.request, 'build_opener', return_value=opener):
            result = desktop_app._probe_existing_instance(private)
        return result, opener

    def test_existing_instance_rejects_unrelated_http_200(self):
        result, _ = self.probe(self.home / 'private', {'ok': True})
        self.assertIsNone(result, 'a reused stale port must not suppress startup')

    def test_existing_instance_matches_workspace_and_protocol(self):
        private = self.home / 'private'
        result, opener = self.probe(private, self.identity(private))
        self.assertEqual(result, 'http://127.0.0.1:18555/#due')
        self.assertEqual(opener.open.call_args.args[0], 'http://127.0.0.1:18555/api/identity')

    def test_existing_instance_rejects_other_workspace_or_protocol(self):
        for field, value in [('application', 'Other'), ('protocol', 2),
                             ('root_identity', 'wrong'), ('config_identity', 'wrong')]:
            with self.subTest(field=field):
                private = self.home / field
                identity = self.identity(private)
                identity[field] = value
                result, _ = self.probe(private, identity)
                self.assertIsNone(result)

    def test_existing_instance_rejects_redirect(self):
        private = self.home / 'private'
        result, _ = self.probe(private, self.identity(private), final_url='https://synthetic.invalid/')
        self.assertIsNone(result)
        self.assertIsNone(desktop_app._NoProbeRedirect().redirect_request(
            None, None, 302, 'Found', {}, 'https://synthetic.invalid/'))

    def test_workspace_respects_recordings_config_and_preserves_bytes(self):
        private = self.home / 'private'
        private.mkdir()
        recordings = self.home / 'saved recordings'
        cfg = {'canvas_url': 'https://canvas.example.invalid',
               'data_root': str(private / 'data'), 'recordings_root': str(recordings)}
        raw = json.dumps(cfg).encode()
        (private / 'config.json').write_bytes(raw)
        result = desktop_app.ensure_workspace(private)
        self.assertEqual(result, (private / 'config.json', private / 'data', recordings))
        self.assertEqual((private / 'config.json').read_bytes(), raw)

    def test_workspace_rejects_divergent_data_root_before_creating_database(self):
        private = self.home / 'private'
        private.mkdir()
        cfg = {'canvas_url': 'https://canvas.example.invalid',
               'data_root': str(self.home / 'existing data'),
               'recordings_root': str(private / 'recordings')}
        raw = json.dumps(cfg).encode()
        (private / 'config.json').write_bytes(raw)
        with self.assertRaisesRegex(ValueError, 'data_root'):
            desktop_app.ensure_workspace(private)
        self.assertEqual((private / 'config.json').read_bytes(), raw)
        self.assertFalse(list(self.home.rglob('*.sqlite3')))

    def test_windows_close_finishes_accepted_write_before_releasing_lease(self):
        # Real ThreadingHTTPServer request lifecycle, using socketpair rather
        # than any listener. Hold an accepted save across native window close.
        started, release = threading.Event(), threading.Event()
        worker_finished = threading.Event()
        lease_observations = []
        saved = self.home / 'saved-note.txt'

        class Request(socketserver.BaseRequestHandler):
            def handle(self):
                started.set()
                if not release.wait(5):
                    raise AssertionError('fixture did not release save')
                saved.write_text('synthetic saved note', encoding='utf-8')
                worker_finished.set()

        class Server(http.server.ThreadingHTTPServer):
            def __init__(self, address, handler):
                super().__init__(address, Request, bind_and_activate=False)
                self.server_port = 18555
                self.stopping = threading.Event()

            def serve_forever(self):
                self.process_request(left, ('synthetic', 0))
                self.stopping.wait(5)

            def shutdown(self):
                self.stopping.set()

        @contextlib.contextmanager
        def writer_lease(data):
            yield
            lease_observations.append(worker_finished.is_set())

        workbench = types.ModuleType('workbench_server')
        workbench.writer_lease = writer_lease
        workbench.Workbench = lambda *args: types.SimpleNamespace()
        workbench.Handler = http.server.BaseHTTPRequestHandler
        runtime = types.ModuleType('rc_runtime')
        runtime.configure = lambda wb: None

        def close_window(*args):
            self.assertTrue(started.wait(5))
            # Accepted save completes while shutdown/server_close is running.
            timer = threading.Timer(0.1, release.set)
            timer.start()
            self.addCleanup(timer.join)
            return True

        left, right = socket.socketpair()
        self.addCleanup(right.close)
        self.addCleanup(left.close)
        self.addCleanup(release.set)
        with patch.dict(sys.modules, workbench_server=workbench, rc_runtime=runtime), \
                patch.object(desktop_app, '_init_stdio_and_tls'), \
                patch.object(desktop_app, '_run_native_window', side_effect=close_window), \
                patch.object(desktop_app.http.server, 'ThreadingHTTPServer', Server):
            try:
                desktop_app.main(['--base-dir', str(self.home / 'workspace')])
                self.assertEqual(lease_observations, [True], 'writer lease released while accepted save still writes')
                self.assertEqual(saved.read_text(encoding='utf-8'), 'synthetic saved note')
                self.assertFalse((self.home / 'workspace/logs/runtime.json').exists())
            finally:
                release.set()
                self.assertTrue(worker_finished.wait(5))

    def test_swift_closed_crash_and_supported_route(self):
        self.assertIsNotNone(shutil.which('swiftc'))
        source = (ROOT / 'macos/DesktopHost.swift').read_text(encoding='utf-8')
        # Exact production handlers; AppKit/WebKit calls are synthetic boundaries.
        show = source.split('    func show(_ destination: String) {', 1)[1].split('    @objc func openSettings', 1)[0]
        crash = source.split('    func webViewWebContentProcessDidTerminate(_ webView:WKWebView) {', 1)[1].split('    private func scheduleContentProcessRecovery()', 1)[0]
        fixture = r'''
import Foundation
final class FakeApp {func activate(ignoringOtherApps:Bool){}}
let NSApp=FakeApp()
final class FakeWindow {func makeKeyAndOrderFront(_ sender:Any?){}}
final class WKWebView {
    var url:URL?=URL(string:"http://127.0.0.1:18555/#timetable")
    func evaluateJavaScript(_ script:String){}
}
final class Host {
    var window:FakeWindow?=FakeWindow(), web=WKWebView(), route="timetable"
    var windowClosed=true, hasLoadedPage=true, navigationFinished=true
    var connectionGeneration=0, contentProcessRecoveryInFlight=false
    var activeNavigation:Int?=1, pendingDestination:String?
    var starts=0, checks=0, recoveries=0
    func finishConnection(){}
    func reconnect(){starts += 1}
    func recheckService(){checks += 1}
    func scheduleContentProcessRecovery(){recoveries += 1}
    func show(_ destination:String) {
SHOW
    func webViewWebContentProcessDidTerminate(_ webView:WKWebView) {
CRASH
}
let host=Host()
host.webViewWebContentProcessDidTerminate(host.web)
let invalidated = !host.hasLoadedPage && !host.navigationFinished && host.activeNavigation == nil
let silent = host.recoveries == 0 && host.windowClosed
host.show("timetable")
let reopened = host.starts == 1 && host.checks == 0
let routed = host.route == "timetable"
let report:[String:Bool] = ["closed_crash_invalidates_document":invalidated,
    "closed_crash_does_not_reopen":silent,"reopen_loads_new_document":reopened,
    "timetable_route_retained":routed]
print(String(data:try! JSONSerialization.data(withJSONObject:report),encoding:.utf8)!)
'''.replace('SHOW', show).replace('CRASH', crash)
        main = self.home / 'main.swift'
        main.write_text(fixture, encoding='utf-8')
        executable = self.home / 'handlers'
        result = subprocess.run(['swiftc', '-module-cache-path', str(self.home / 'modules'),
                                 str(main), '-o', str(executable)],
                                env=dict(os.environ), capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        run = subprocess.run([str(executable)], env=dict(os.environ),
                             capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertTrue(all(report.values()), report)

    def test_recovery_script_with_complete_public_page(self):
        self.assertIsNotNone(shutil.which('node'))
        source = (ROOT / 'macos/DesktopHost.swift').read_text(encoding='utf-8')
        script = source.split('        let script = """', 1)[1].split('        """', 1)[0]
        program = r'''
const assert=require('node:assert/strict'), vm=require('node:vm');
const {Host}=require(process.argv[1]);
(async()=>{
  const h=new Host(); await h.settle();
  await h.click('nav a[data-page=due]');
  h.document.readyState='complete';
  assert.equal(h.window.campuskeepPageReady,true);
  await h.openDraft();
  const run=async()=>{
    const result=vm.runInContext('(async()=>{'+SCRIPT+'})()',h.context);
    for(let i=0;i<10;i++){await h.micro();h.clock.advance(16);await h.settle();}
    return result;
  };
  assert.equal(await run(),'ready'); h.preserved(true,false);
  h.fetchImpl=async()=>{throw Error('synthetic offline')};
  assert.equal(await run(),'page_not_ready'); h.preserved(true,false);
  assert.equal(h.forbidden.length,0);
  h.clock.timers.clear(); console.log('native refresh: full page, offline failure, draft preserved');
})().catch(e=>{console.error(e);process.exitCode=1});
'''.replace('SCRIPT', json.dumps(script))
        result = subprocess.run(['node', '-e', program, str(ROOT / 'tests/starfleet_frontend_harness.cjs')],
                                cwd=ROOT, env={k: v for k, v in os.environ.items()
                                               if k not in ('NODE_OPTIONS', 'NODE_PATH')},
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)


if __name__ == '__main__':
    unittest.main()
