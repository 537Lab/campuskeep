"""macOS 原生壳零灰屏静默恢复守护测试：已加载页面切回窗口/唤醒绝不弹出全屏遮罩。"""
from pathlib import Path
import contextlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MacOSZeroFlashRecoveryTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "真实 DesktopHost + WKWebView 测试仅在 macOS 执行")
    def test_production_lifecycle_with_real_webkit(self):
        self.assertIsNotNone(shutil.which("swiftc"), "macOS 原生回归需要 swiftc")
        # 只有服务执行边界和页面数据使用合成 fixture，宿主及 WebKit 均真实编译执行。
        page = b"""<!doctype html><meta charset="utf-8"><title>Recovery fixture</title>
<input id="draft"><input id="due-search"><input id="file-search"><script>
window.mode = 'success';
window.waiters = [];
window.refreshCalls = 0;
window.campuskeepPageReady = true;
function fixtureRefresh() {
    window.refreshCalls++;
    if (window.mode === 'throw') throw new Error('synthetic throw');
    if (window.mode === 'reject') return Promise.reject(new Error('synthetic reject'));
    if (window.mode === 'delay') return new Promise(resolve => {
        window.waiters.push(() => { window.campuskeepPageReady = true; resolve(); });
    });
    if (window.mode !== 'not_ready') window.campuskeepPageReady = true;
    return Promise.resolve();
}
Object.defineProperty(window, 'refresh', {
    get() { return window.mode === 'missing' ? undefined : fixtureRefresh; }
});
window.addEventListener('load', () => {
    window.webkit.messageHandlers.campuskeepPage.postMessage('ready');
});
</script>"""

        class FixtureHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(page)

            def log_message(self, *_args):
                pass

        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            temporary = Path(directory)
            # HOME/偏好设置、编译缓存与运行临时文件均留在系统临时目录，不写用户目录。
            environment = os.environ.copy()
            for key, name in (("HOME", "home"), ("CFFIXED_USER_HOME", "home"),
                              ("TMPDIR", "tmp"), ("CLANG_MODULE_CACHE_PATH", "modules"),
                              ("SWIFT_MODULECACHE_PATH", "modules")):
                location = temporary / name
                location.mkdir(exist_ok=True)
                environment[key] = str(location)
            main = temporary / "main.swift"
            main.write_text((ROOT / "tests/native_starfleet_v2_r1_recovery.swift").read_text(encoding="utf-8"), encoding="utf-8")
            executable = temporary / "recovery"
            compiled = subprocess.run(
                ["swiftc", "-module-cache-path", str(temporary / "modules"),
                 str(ROOT / "macos/DesktopHost.swift"),
                 str(ROOT / "macos/NativeNotifications.swift"), str(main),
                 "-framework", "AppKit", "-framework", "WebKit",
                 "-framework", "UserNotifications", "-o", str(executable)],
                cwd=temporary, env=environment, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(compiled.returncode, 0, compiled.stderr + compiled.stdout)
            ports = []
            for _ in range(2):
                server = stack.enter_context(http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler))
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                stack.callback(thread.join, 5)
                stack.callback(server.shutdown)
                ports.append(str(server.server_port))
            result = subprocess.run(
                [str(executable), *ports], cwd=temporary, env=environment,
                capture_output=True, text=True, timeout=180,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            reports = [line.removeprefix("RESULT_JSON=") for line in result.stdout.splitlines()
                       if line.startswith("RESULT_JSON=")]
            self.assertEqual(len(reports), 1, output)
            report = json.loads(reports[0])
            self.assertEqual(report["status"], "PASS", output)
            self.assertEqual(report["failures"], [], output)
            self.assertTrue(report["checks"], output)
            self.assertIs(report["actual_wkwebview"], True, output)
            self.assertIs(report["physical_sleep"], False, output)
            self.assertIs(report["installed_app_acceptance"], False, output)

    def test_loaded_page_never_shows_gray_recovery_cover(self):
        swift = (ROOT / "macos" / "DesktopHost.swift").read_text(encoding="utf-8")
        # 首次就绪后，任何常规状态更新和后台复核都不能重新显示全屏层。
        self.assertIn("private(set) var hasEverLoadedPage = false", swift)
        self.assertIn("let showsCover = cover ?? !hasEverLoadedPage", swift)
        self.assertIn("statusCover.isHidden = !showsCover", swift)
        self.assertIn("statusBanner.isHidden = showsCover || !canRetry", swift)
        self.assertIn("hasEverLoadedPage=true", swift)
        self.assertIn("let needsCover = !hasEverLoadedPage || showRetryCover", swift)
        self.assertIn("else if self.hasLoadedPage && self.serviceNeedsRefresh", swift)
        # 2. 彻底禁止后台恢复闪烁“正在验证本地页面恢复…”全屏灰幕
        self.assertNotIn("正在验证本地页面恢复", swift)
        self.assertNotIn("Verifying page recovery", swift)

    def test_native_fixture_exercises_appearance_and_find(self):
        swift = (ROOT / "macos" / "DesktopHost.swift").read_text(encoding="utf-8")
        fixture = (ROOT / "tests" / "native_starfleet_v2_r1_recovery.swift").read_text(encoding="utf-8")
        self.assertIn("#due-search", swift)
        self.assertIn("#file-search", swift)
        self.assertIn('message.body as? [String:Any])?["theme"] as? String', swift)
        self.assertIn('"CampusKeep.DesktopAppearance"', swift)
        self.assertIn("postMessage({theme:'dark'})", fixture)
        self.assertIn("effectiveAppearance.bestMatch", fixture)
        self.assertIn('appearanceDefaults.string(forKey:"CampusKeep.DesktopAppearance")', fixture)
        self.assertIn('document.activeElement.id===\'due-search\'', fixture)
        self.assertIn('document.activeElement.id===\'file-search\'', fixture)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "仅在 macOS 环境执行 Swift 类型检查")
    def test_macos_swift_typechecks_cleanly(self):
        res = subprocess.run(
            [
                "swiftc", "-typecheck",
                "macos/LocalService.swift",
                "macos/DesktopHost.swift",
                "macos/NativeNotifications.swift",
                "macos/main.swift",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=45,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)


if __name__ == "__main__":
    unittest.main()
