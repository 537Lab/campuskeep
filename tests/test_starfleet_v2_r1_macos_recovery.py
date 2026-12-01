"""真实 DesktopHost/WKWebView 门禁；合成页面，不代表安装版或真实唤醒验收。"""
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PAGE = b"""<!doctype html><meta charset=utf-8><input id=draft><script>
window.campuskeepPageReady=true;window.mode='success';window.waiters=[];window.refreshCalls=0;
Object.defineProperty(window,'refresh',{get(){
 if(mode==='missing')return undefined;
 return function(){
  window.refreshCalls++;
  if(mode==='throw')throw Error('synthetic');
  if(mode==='reject')return Promise.reject(Error('synthetic'));
  if(mode==='not_ready')return Promise.resolve();
  if(mode==='delay')return new Promise(resolve=>waiters.push(()=>{campuskeepPageReady=true;resolve()}));
  return Promise.resolve().then(()=>{campuskeepPageReady=true});
 };
}});
</script>"""


class MacOSRecovery(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "仅 macOS 验证真实 DesktopHost/WKWebView；当前平台跳过")
    def test_production_lifecycle_with_real_webkit(self):
        # 必须在开端口或调用 xcrun 前跳过；macOS 工具或执行失败仍是错误。
        if sys.platform != 'darwin':
            self.skipTest('仅 macOS 验证真实 DesktopHost/WKWebView；不覆盖物理睡眠或安装包')
        requests = []

        class Fixture(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(PAGE)))
                self.end_headers()
                self.wfile.write(PAGE)

            def do_POST(self):
                self.send_error(403)

            def log_message(self, *args):
                pass

        servers = [http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fixture)
                   for _ in range(2)]
        threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
        for thread in threads:
            thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix='campuskeep-recovery-') as raw:
                tmp = Path(raw)
                (tmp / 'main.swift').write_bytes(
                    (ROOT / 'tests/native_starfleet_v2_r1_recovery.swift').read_bytes())
                command = ['xcrun', 'swiftc', '-module-cache-path', str(tmp / 'modules'),
                           str(ROOT / 'macos/DesktopHost.swift'),
                           str(ROOT / 'macos/NativeNotifications.swift'),
                           str(tmp / 'main.swift'), '-o', str(tmp / 'check')]
                compiled = subprocess.run(command, capture_output=True, text=True, timeout=120)
                print('Swift fixture compile exit:', compiled.returncode)
                self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
                run = subprocess.run([str(tmp / 'check')] + [str(s.server_port) for s in servers],
                                     capture_output=True, text=True, timeout=90, cwd=str(tmp))
                print(run.stdout)
                print('Swift fixture run exit:', run.returncode)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                result = json.loads(next(line.split('=', 1)[1] for line in run.stdout.splitlines()
                                         if line.startswith('RESULT_JSON=')))
                self.assertEqual(result['status'], 'PASS')
                self.assertTrue(result['actual_wkwebview'])
                self.assertFalse(result['physical_sleep'])
                self.assertFalse(result['installed_app_acceptance'])
                self.assertEqual(result['failures'], [])
                self.assertEqual(len(result['checks']), 57, '当前夹具的全部原生断言均须执行并通过')
                self.assertEqual(len(requests), 3, '两个测试宿主各首次加载一次，换端口加载一次；同端口恢复不得重载')
        finally:
            for server in servers:
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join(5)


class RecoveryRunnerBoundary(unittest.TestCase):
    def test_non_macos_skips_before_server_or_compiler(self):
        # 直接运行真实测试方法，证明平台跳过发生在任何副作用之前。
        with mock.patch.object(sys, 'platform', 'linux'), \
                mock.patch.object(http.server, 'ThreadingHTTPServer', side_effect=AssertionError('禁止开端口')), \
                mock.patch.object(subprocess, 'run', side_effect=AssertionError('禁止调用 xcrun')):
            result = unittest.TestResult()
            MacOSRecovery('test_production_lifecycle_with_real_webkit').run(result)
        self.assertEqual(len(result.skipped), 1)
        self.assertIn('仅 macOS', result.skipped[0][1])
        self.assertEqual(result.errors + result.failures, [])

    @unittest.skipUnless(sys.platform == "darwin", "仅 macOS 验证原生编译/执行失败边界")
    def test_macos_failures_are_never_reported_as_skip_or_pass(self):
        # 外层 runner 的负例只模拟进程边界，不把模拟结果算成原生验收。
        cases = [
            ('missing_xcrun', FileNotFoundError('xcrun')),
            ('compile_failed', [subprocess.CompletedProcess([], 7, '', 'compile failed')]),
            ('run_failed', [subprocess.CompletedProcess([], 0, '', ''),
                            subprocess.CompletedProcess([], 9, '', 'run failed')]),
            ('run_timeout', [subprocess.CompletedProcess([], 0, '', ''),
                             subprocess.TimeoutExpired('fixture', 90)]),
        ]
        for name, outcomes in cases:
            with self.subTest(name=name), mock.patch.object(sys, 'platform', 'darwin'), \
                    mock.patch.object(http.server, 'ThreadingHTTPServer') as server_factory, \
                    mock.patch.object(threading, 'Thread'), \
                    mock.patch.object(subprocess, 'run', side_effect=outcomes):
                server_factory.return_value.server_port = 12345
                result = unittest.TestResult()
                MacOSRecovery('test_production_lifecycle_with_real_webkit').run(result)
                self.assertEqual(result.skipped, [])
                self.assertFalse(result.wasSuccessful())
                self.assertEqual(len(result.errors) + len(result.failures), 1)
                self.assertEqual(server_factory.return_value.shutdown.call_count, 2)
                self.assertEqual(server_factory.return_value.server_close.call_count, 2)

    @unittest.skipUnless(sys.platform == "darwin", "仅 macOS 验证测试临时目录退出清理")
    def test_missing_tmpdir_cleans_scratch_on_every_process_failure(self):
        # 真实临时目录及嵌套缓存，模拟进程失败；不得读取家目录或遗留测试文件。
        temporary_directory = tempfile.TemporaryDirectory
        cases = [
            ('missing_xcrun', FileNotFoundError('xcrun'), 1),
            ('compile_failed', [subprocess.CompletedProcess([], 7, '', 'compile failed')], 1),
            ('run_failed', [subprocess.CompletedProcess([], 0, '', ''),
                            subprocess.CompletedProcess([], 9, '', 'run failed')], 2),
            ('run_timeout', [subprocess.CompletedProcess([], 0, '', ''),
                             subprocess.TimeoutExpired('fixture', 90)], 2),
        ]
        for name, outcomes, process_calls in cases:
            directories = []

            def create_directory(*args, **kwargs):
                self.assertNotIn('dir', kwargs, '使用标准库默认临时目录，不指定家目录回退')
                directory = temporary_directory(*args, **kwargs)
                directories.append(Path(directory.name))
                nested = Path(directory.name) / 'modules/nested'
                nested.mkdir(parents=True)
                (nested / 'synthetic-cache').write_text('temporary')
                return directory

            with self.subTest(name=name), mock.patch.dict(os.environ), \
                    mock.patch.object(Path, 'home', side_effect=AssertionError('禁止读取家目录')), \
                    mock.patch.object(tempfile, 'TemporaryDirectory', side_effect=create_directory), \
                    mock.patch.object(http.server, 'ThreadingHTTPServer'), \
                    mock.patch.object(threading, 'Thread'), \
                    mock.patch.object(subprocess, 'run', side_effect=outcomes) as run:
                os.environ.pop('TMPDIR', None)
                result = unittest.TestResult()
                MacOSRecovery('test_production_lifecycle_with_real_webkit').run(result)
                self.assertFalse(result.wasSuccessful())
                self.assertEqual(result.skipped, [])
                self.assertEqual(run.call_count, process_calls)
                self.assertEqual(len(directories), 1)
                self.assertFalse(directories[0].exists(), '异常退出也必须完整清理嵌套缓存')


if __name__ == '__main__':
    unittest.main()
