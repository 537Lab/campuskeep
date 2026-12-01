"""v6.10.17 全盘排雷专项回归单元测试（覆盖网络代理、跨平台文件系统、时区、更新、通知与设置项联动）。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from pathlib import Path, PureWindowsPath
from unittest.mock import MagicMock, patch

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

import app_updater
import notifier
import platform_compat
import rc_runtime
import semester_archive
import sync


class DeepSweepFixesTests(unittest.TestCase):
    def test_safe_http_proxies_filters_socks5_and_protects_loopback(self):
        with patch.object(
            platform_compat.urllib.request,
            "getproxies",
            return_value={
                "http": "socks5://127.0.0.1:7890",
                "https": "socks5h://127.0.0.1:7890",
                "all": "socks5://127.0.0.1:7890",
            },
        ), patch.object(platform_compat.urllib.request, "proxy_bypass", return_value=False):
            self.assertEqual(platform_compat.safe_http_proxies("https://canvas.example.edu"), {})

        with patch.object(
            platform_compat.urllib.request,
            "getproxies",
            return_value={"https": "127.0.0.1:7890", "http": "http://127.0.0.1:7890"},
        ), patch.object(platform_compat.urllib.request, "proxy_bypass", return_value=False):
            self.assertEqual(
                platform_compat.safe_http_proxies("https://canvas.example.edu"),
                {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"},
            )
            # 本机回环服务（Ollama / OAuth 回调 / 127.1 / IPv4-mapped IPv6）绝不被代理劫持
            self.assertEqual(platform_compat.safe_http_proxies("http://127.0.0.1:11434/v1"), {})
            self.assertEqual(platform_compat.safe_http_proxies("http://localhost:1455/callback"), {})
            self.assertTrue(platform_compat.is_loopback_url("http://127.1:11434"))
            self.assertTrue(platform_compat.is_loopback_url("http://[::ffff:127.0.0.1]:11434"))
            # 复用的 ProxyHandler 逐请求执行回环保护
            handler = platform_compat.safe_proxy_handler("https://canvas.example.edu")
            loop_req = platform_compat.urllib.request.Request("http://127.0.0.1:11434/v1")
            self.assertIsNone(handler.proxy_open(loop_req, handler.proxies["http"], "http"))
            self.assertFalse(loop_req.has_proxy())

    def test_windows_reserved_names_trailing_dots_and_utf16_max_path(self):
        for raw in ("CON", "PRN.txt", "AUX.pdf", "NUL", "COM1.txt", "COM9", "LPT1.pdf", "LPT9", "con .pdf", "COM¹.txt"):
            cleaned = sync.safe(raw)
            self.assertFalse(PureWindowsPath(cleaned).is_reserved(), f"reserved name leaked: {raw} -> {cleaned}")
            arch = semester_archive._safe_filename(raw)
            self.assertFalse(PureWindowsPath(arch).is_reserved(), f"archive reserved leaked: {raw} -> {arch}")

        # 截断后不能再出现尾点
        long_dot = "a" * 159 + ".pdf"
        arch_clean = semester_archive._safe_filename(long_dot)
        self.assertFalse(arch_clean.endswith("."))
        self.assertTrue(arch_clean.endswith(".pdf"))

        # 扩展汉字按 UTF-16 代码单元受控，不会变成 300 单元单段
        astral = sync.safe("\U00020000" * 150)
        self.assertLessEqual(len(astral.encode("utf-16-le")) // 2, 140)

        # Windows 路径总长 + 临时后缀预算严格控制在 260 UTF-16 单元以内
        root = Path("C:/CampusKeepTest/张 三/AppData/Local/CampusKeep/data/courses/course_123456/files/123456/" + "a" * 64)
        fitted = platform_compat.fit_path_for_windows(root, sync.safe("讲义" * 73 + ".pdf"), reserve_suffix_units=44)
        final_units = len(str(fitted).encode("utf-16-le")) // 2
        part_units = len(str(fitted.with_name(fitted.name + ".part-" + "b" * 32)).encode("utf-16-le")) // 2
        self.assertLessEqual(final_units, 210)
        self.assertLessEqual(part_units, 255)
        self.assertTrue(fitted.name.endswith(".pdf"))

    def test_atomic_replace_retries_on_windows_permission_error(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "a.tmp"
            dst = Path(td) / "a.json"
            src.write_text("ok", encoding="utf-8")
            attempts = {"n": 0}
            real_replace = os.replace

            def flaky(a, b):
                attempts["n"] += 1
                if attempts["n"] < 3:
                    raise PermissionError("mock sharing violation")
                return real_replace(a, b)

            with patch.object(platform_compat.sys, "platform", "win32"), patch.object(
                platform_compat.os, "replace", side_effect=flaky
            ), patch.object(platform_compat.time, "sleep"):
                platform_compat.atomic_replace_with_retry(src, dst)
            self.assertEqual(attempts["n"], 3)
            self.assertEqual(dst.read_text(encoding="utf-8"), "ok")

            # 持续失败耗尽重试次数（含 retries=1 与 retries=6）必须抛出 PermissionError，绝不静默返回
            for n in (1, 6):
                with patch.object(platform_compat.sys, "platform", "win32"), patch.object(
                    platform_compat.os, "replace", side_effect=PermissionError("locked")
                ) as rep, patch.object(platform_compat.time, "sleep"):
                    with self.assertRaises(PermissionError):
                        platform_compat.atomic_replace_with_retry(src, dst, retries=n)
                    self.assertEqual(rep.call_count, n)

    def test_windows_updater_script_unicode_rollback_and_launch_guard(self):
        script = app_updater.build_windows_apply_script(
            "C:/校园 %TMP%/CampusKeep",
            "C:/CampusKeepTest/张 三/staged",
            "CampusKeep.exe",
            42,
            "C:/CampusKeepTest/张 三/cleanup",
        )
        self.assertIn("-LiteralPath", script)
        self.assertIn("$LASTEXITCODE -ge 8", script)
        self.assertIn("rolling back", script)

        with tempfile.TemporaryDirectory() as td:
            priv = Path(td).resolve()
            (priv / "tmp").mkdir(parents=True)
            (priv / "data").mkdir(parents=True)
            cfg = priv / "config.json"
            cfg.write_text(json.dumps({"canvas_url": "https://canvas.example.invalid", "data_root": str(priv / "data")}), encoding="utf-8")
            with patch.dict(os.environ, {"CAMPUSKEEP_CONFIG": str(cfg)}):
                up = app_updater.AppUpdater.__new__(app_updater.AppUpdater)
                up.private_dir = priv
                up._lock = threading.Lock()
                up._state = {"status": "ready"}
                up._staged = {
                    "version": "6.10.17",
                    "staged_path": str(priv / "stage"),
                    "cleanup_dir": str(priv / "stage"),
                    "target": {"supported": True, "path": str(priv / "app"), "exe_path": str(priv / "app" / "CampusKeep.exe")},
                }
                up.launch_guard_setter = lambda a, v: setattr(rc_runtime._launch, a, v)
                launched = []

                def fake_popen(argv, **kw):
                    rc_runtime.check_launch(argv[0], argv)
                    launched.append(argv)

                with patch.object(app_updater.sys, "platform", "win32"), patch.object(
                    rc_runtime.sys, "platform", "win32"
                ), patch.object(
                    app_updater.subprocess, "Popen", side_effect=fake_popen
                ), patch("settings.base_dir", return_value=priv):
                    up.apply_staged()
                self.assertEqual(len(launched), 1)
                self.assertTrue(launched[0][0].lower().endswith("powershell.exe"))
                self.assertTrue(launched[0][-1].endswith(".ps1"))
                # 脚本必须以 UTF-8 BOM 写入以兼容 Windows PowerShell 5.1 中文路径
                self.assertTrue(Path(launched[0][-1]).read_bytes().startswith(b"\xef\xbb\xbf"))

        # 非系统目录伪造同名 powershell.exe / notepad.exe 必须被 check_launch 严格拒绝
        with patch.object(rc_runtime.sys, "platform", "win32"):
            with rc_runtime.allow_os_notification((platform_compat.windows_system_exe("powershell.exe"), "-NoProfile", "-Command", "ToastNotificationManager")):
                with self.assertRaises(PermissionError):
                    rc_runtime.check_launch("/untrusted/powershell.exe", ("powershell", "-NoProfile", "-Command", "ToastNotificationManager"))
            rc_runtime._launch.win_native_argv = (platform_compat.windows_system_exe("notepad.exe"), "C:/demo/a.py")
            try:
                with self.assertRaises(PermissionError):
                    rc_runtime.check_launch("/untrusted/notepad.exe", rc_runtime._launch.win_native_argv)
            finally:
                rc_runtime._launch.win_native_argv = None

    def test_windows_notification_launch_guard_and_failed_not_deduped(self):
        # 1. Windows Toast 必须经过 launch_guard 并被 check_launch 放行
        argv_seen = []

        def fake_run(argv, **kw):
            rc_runtime.check_launch(argv[0], argv)
            argv_seen.append(argv)
            return SimpleNamespaceResult(0)

        class SimpleNamespaceResult:
            def __init__(self, rc):
                self.returncode = rc

        with patch.object(notifier.sys, "platform", "win32"), patch.object(
            rc_runtime.sys, "platform", "win32"
        ), patch.object(
            notifier.subprocess, "run", side_effect=fake_run
        ):
            ok = notifier.send_os_notification("测试", "内容", launch_guard=rc_runtime.allow_os_notification)
        self.assertTrue(ok)
        self.assertEqual(len(argv_seen), 1)

        # 2. 投递失败时不能计入 fired 或永久写入去重集合
        class FakeStore:
            def __init__(self):
                self.saved = {}
            def setting(self, k, d=None):
                return self.saved.get(k, d)
            def set_setting(self, k, v):
                self.saved[k] = v
            def task_states(self):
                return {"t1": {"personal_due": 100, "status": "todo"}}
            def tasks(self):
                return [{"key": "t1", "title": "作业1", "course": "CS1000"}]

        store = FakeStore()
        wb = types.SimpleNamespace(store=store, lock=threading.RLock())
        engine = notifier.ReminderNotifier(wb)
        with patch.object(notifier.time, "time", return_value=101), patch.object(
            notifier, "send_os_notification", return_value=False
        ):
            fired = engine.check_once()
        self.assertEqual(fired, 0)
        self.assertFalse(store.saved.get(notifier.NOTIFIED_KEY))

        # 3. 休眠 48 小时后唤醒仍可补发未完成提醒（7 天窗口）
        with patch.object(notifier.time, "time", return_value=100 + 48 * 3600), patch.object(
            notifier, "send_os_notification", return_value=True
        ):
            fired2 = engine.check_once()
        self.assertEqual(fired2, 1)

    def test_windows_open_source_script_uses_notepad_and_blocks_lnk(self):
        verified_lnk = types.SimpleNamespace(path=Path("C:/CampusKeepTest/demo/bad.lnk"), unchanged=lambda: True)
        with patch.object(rc_runtime.sys, "platform", "win32"):
            with self.assertRaises(ValueError):
                rc_runtime.dispatch_verified(verified_lnk, "open_local_file")

        verified_py = types.SimpleNamespace(path=Path("C:/CampusKeepTest/demo/lecture.py"), unchanged=lambda: True)
        with patch.object(rc_runtime.sys, "platform", "win32"), patch.object(
            platform_compat, "verify_safe_tree_windows", side_effect=lambda p: p
        ), patch.object(platform_compat, "open_path_native", return_value=True) as opened:
            res = rc_runtime.dispatch_verified(verified_py, "open_local_file")
        self.assertTrue(res["ok"])
        self.assertTrue(opened.call_args.kwargs.get("prefer_text_editor"))

    def test_semester_archive_uses_configured_timezone_not_hardcoded_utc8(self):
        import datetime as dt
        import settings
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "config.json"
            cfg.write_text(json.dumps({"canvas_url": "https://canvas.example.invalid", "timezone": "UTC"}), encoding="utf-8")
            with patch.dict(os.environ, {"CAMPUSKEEP_CONFIG": str(cfg)}):
                self.assertEqual(semester_archive._format_ts("2026-10-01T12:00:00Z"), "2026-10-01 12:00")
            # 验证 Windows 注册表时区映射支持美西冬夏令时切换（PST -8 vs PDT -7）
            la_tz = settings.ZoneInfo(settings._WINDOWS_TZ_TO_IANA["Pacific Standard Time"])
            winter = dt.datetime(2026, 1, 15, 12, 0, tzinfo=dt.timezone.utc).astimezone(la_tz)
            summer = dt.datetime(2026, 7, 15, 12, 0, tzinfo=dt.timezone.utc).astimezone(la_tz)
            self.assertEqual(winter.utcoffset(), dt.timedelta(hours=-8))
            self.assertEqual(summer.utcoffset(), dt.timedelta(hours=-7))

    def test_frontend_settings_regressions_with_node(self):
        script = r"""
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const source = fs.readFileSync(process.argv[1], "utf8");
const handlers = {}, messages = [], actions = [];
const content = { innerHTML: "" };
const modal = { open: true, close() { this.open = false; } };
let selectedScope = "course_1";
const state = {
  token: "offline",
  tasks: [],
  courses: [],
  auto_sync: { mode: "periodic", interval: 120 },
  desktop_sync: { course_scope: [1] },
  notifications: { enabled: false, recent: [{ id: "old-a", at: 1 }, { id: "old-b", at: 2 }] },
  workspace_preferences: { setup_wizard_completed: true, auto_download_files: false },
  app_update: { policy: "manual", status: "idle" },
  ai_settings: {
    enabled: true,
    provider: "compatible",
    base_url: "http://127.0.0.1:11434/v1",
    model: "old-model",
    connection: { models: ["old-model", "new-model"] },
    oauth: { providers: {}, flow: { status: "idle" } }
  }
};
const document = {
  querySelector(s) { return s === "#content" ? content : s === "#modal" ? modal : null; },
  querySelectorAll() { return []; },
  addEventListener(k, fn) { (handlers[k] ??= []).push(fn); },
  documentElement: { dataset: { theme: "light" } },
  body: {},
  activeElement: null
};
const window = {
  addEventListener() {},
  matchMedia() { return { matches: false, addEventListener() {} }; },
  webkit: { messageHandlers: { campuskeepNotifications: { postMessage(x) { messages.push(x); } } } }
};
const location = { hash: "#settings?tab=ai" };
const sandbox = {
  window, document, location,
  navigator: { platform: "MacIntel" },
  localStorage: { getItem() { return null; } },
  URLSearchParams, console, AbortController,
  setTimeout() { return 1; }, clearTimeout() {}, setInterval() { return 1; }, clearInterval() {},
  fetch: async (url, opts) => {
    const body = opts?.body ? JSON.parse(opts.body) : {};
    if (opts?.body) actions.push(body);
    if (url.startsWith("/api/state")) return { ok: true, json: async () => state };
    if (body.action === "semester_archive_preview") {
      return { ok: true, json: async () => ({ ok: true, preview: { courses: [{ scope: selectedScope }], summary: { courses_count: 1 } } }) };
    }
    return { ok: true, json: async () => ({ ok: true }) };
  }
};
sandbox.globalThis = sandbox;
const hook = "\n window.__probe={setState(v){S=v;},renderAll,loadArchivePreview,getPreviewBusy(){return archivePreviewLoading;}};\n})();";
vm.runInNewContext(source.replace("\n  refresh();\n})();", hook), sandbox);
(async () => {
  // 1. 禁用提醒后刷新不重放历史通知
  await window.CK.refresh();
  assert(!messages.some((m) => m.action === "send_now"), "disabled notifications must not replay send_now");

  // 2. 点击模型 chip 后重绘保留新模型
  const picked = { dataset: { pickAiModel: "new-model" } };
  await handlers.click[0]({ target: { closest(s) { return s === "[data-pick-ai-model]" ? picked : null; } } });
  window.__probe.renderAll();
  const modelTag = content.innerHTML.match(/<input id="ai-model"[^>]*>/)[0];
  assert(modelTag.includes('value="new-model"'), "ai-model input must keep selected chip value");

  // 3. 课表弹窗跳转课程关闭 modal
  const go = { dataset: { go: "course?id=course_1" }, hasAttribute(a) { return a === "data-close-modal"; } };
  await handlers.click[0]({ target: { closest(s) { return s === "[data-go]" ? go : null; } } });
  assert.strictEqual(modal.open, false, "data-go with data-close-modal must close modal");

  // 4. 归档预览刷新后按钮恢复可用且同步最新课程范围
  location.hash = "#settings?tab=updates";
  await window.__probe.loadArchivePreview(true);
  selectedScope = "course_2";
  await window.__probe.loadArchivePreview(true);
  const refreshTag = content.innerHTML.match(/<button[^>]*id="archive-refresh-preview"[^>]*>/)[0];
  assert(!refreshTag.includes("disabled"), "archive refresh button must not stick disabled");
  await handlers.click[0]({ target: { closest(s) { return s === "#archive-export-btn" ? {} : null; } } });
  const exportAct = actions.find((a) => a.action === "semester_archive_export");
  assert.deepStrictEqual(exportAct.scopes, ["course_2"], "archive export must track refreshed course scope");

  // 5. 新手引导取消自动同步显式下发 mode=manual
  await handlers.change[0]({ target: { id: "wizard-opt-auto-sync", checked: false } });
  await handlers.submit[0]({ target: { id: "wizard-courses-form", querySelectorAll() { return [{ value: "1" }]; } }, preventDefault() {} });
  const autoAct = actions.find((a) => a.action === "configure_auto_sync");
  assert(autoAct && autoAct.mode === "manual", "wizard unchecking auto sync must disable existing periodic mode");
})().catch((e) => { console.error(e); process.exit(1); });
"""
        res = subprocess.run(["node", "-e", script, str(REPO / "src" / "web" / "app.js")], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

    def test_multiline_token_normalized_and_server_ping_available(self):
        import channel_credentials
        saved_tokens = []

        class FakeStore:
            def __init__(self):
                self.data = {}
            def setting(self, k, d=None):
                return self.data.get(k, d)
            def set_setting(self, k, v):
                self.data[k] = v

        wb = types.SimpleNamespace(store=FakeStore(), lock=threading.RLock())
        cfg = {"app_channel": "stable", "canvas_url": "https://canvas.example.edu"}
        with patch.object(channel_credentials, "configured_channel", return_value="stable"), patch(
            "keychain_setup.save", side_effect=lambda tok, svc: saved_tokens.append(tok)
        ), patch("keychain_setup.forget_canvas"):
            res = channel_credentials.save(wb, cfg, {"action": "canvas_credential", "token": "13277~abc123\r\ndef456\n"})
        self.assertTrue(res["ok"])
        self.assertEqual(saved_tokens, ["13277~abc123def456"])
        # 确保 OFFLINE_RC 模式下 /api/ping 在白名单内
        ws_src = (REPO / "src" / "workbench_server.py").read_text(encoding="utf-8")
        self.assertIn("'/api/ping'", ws_src)

    def test_windows_custom_base_dir_pointer_and_env(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("win_desktop_app", str(REPO / "windows" / "desktop_app.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as td:
            custom = Path(td) / "ExtCampusKeep"
            with patch.dict(os.environ, {"CAMPUSKEEP_BASE_DIR": ""}, clear=False):
                resolved, is_custom = mod._resolve_windows_base_dir(str(custom))
                self.assertTrue(is_custom)
                self.assertEqual(resolved, custom)
                self.assertEqual(platform_compat.default_base_dir("CampusKeep"), custom)
            os.environ.pop("CAMPUSKEEP_BASE_DIR", None)

    def test_canvas_school_directory_presets_and_picker(self):
        js = (REPO / "src" / "web" / "app.js").read_text(encoding="utf-8")
        css = (REPO / "src" / "web" / "app.css").read_text(encoding="utf-8")
        self.assertIn("const CANVAS_SCHOOL_PRESETS = [", js)
        self.assertIn("renderSchoolPickerHtml('wizard'", js)
        self.assertIn("renderSchoolPickerHtml('canvas'", js)
        self.assertIn("syncTokenJumpButton(", js)
        self.assertIn(".school-picker", css)
        import re
        origins = re.findall(r"origin:\s*'(https://[^']+)'", js)
        self.assertGreaterEqual(len(origins), 20)
        for origin in origins:
            self.assertNotIn(".invalid", origin)
            self.assertNotIn("/profile", origin)

    def test_sync_pipeline_advances_on_partial_course_permissions(self):
        rc_src = (REPO / "src" / "rc_runtime.py").read_text(encoding="utf-8")
        self.assertIn("_PIPELINE_DONE_STATES = ('success', 'partial')", rc_src)
        self.assertIn("fs.get('status') in _PIPELINE_DONE_STATES", rc_src)
        self.assertIn("fd.get('status') in _PIPELINE_DONE_STATES", rc_src)

    def test_batch_download_rotates_client_and_exceeds_50_file_cap(self):
        """验证批量下载突破 50 份上限且在单会话 140 请求预算临近耗尽时自动轮换客户端持续完成。"""
        import desktop_files
        self.assertGreaterEqual(desktop_files.DesktopDownload.MAX_BATCH_FILES, 1000)

        created_clients = []

        class FakeClient:
            def __init__(self, budget=140):
                self.budget = budget
                self.used = 0
                self.expires = time.monotonic() + 600
                self.closed = False
                self.origin = "https://canvas.example.edu"
                created_clients.append(self)

            def get(self, path):
                self.used += 1
                if path == "/api/v1/users/self/profile":
                    return {"data": {"id": 42}}
                raise AssertionError(f"unexpected get {path}")

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as td:
            wb = types.SimpleNamespace(root=Path(td), closed=False)
            desktop = types.SimpleNamespace(read_client=lambda budget=140: FakeClient(budget=budget))
            dl = desktop_files.DesktopDownload(wb, desktop, types.SimpleNamespace(state=lambda: {"status": "idle"}))

            def fake_download_single(entry, client, transport, principal, publish, deadline, verify_principal=True):
                # 模拟每个文件消耗 5 次请求（meta + redirects + body），60 份共需 300 次请求 > 140
                client.used += 5
                return entry["key"], 128

            dl._download_single = fake_download_single
            entries = [{"key": f"k{i}", "name": f"file_{i}.pdf"} for i in range(60)]
            dl.run_batch(entries, transport=object())
            st = dl.state()
            self.assertEqual(st["status"], "success")
            self.assertEqual(st["batch"]["done"], 60)
            self.assertEqual(st["batch"]["failed"], 0)
            self.assertGreaterEqual(len(created_clients), 3)
            self.assertTrue(all(c.closed for c in created_clients))

    def test_v61021_network_matrix_ipv6_fakeip_dualstack_and_noproxy(self):
        """验证 TUN IPv6 Fake-IP (fc00::/18)、混合污染 DNS 过滤、双栈交错、NO_PROXY 不遮蔽系统代理与 WebView2 剔除 <-loopback>。"""
        import c1_redirects, socket as _sock
        fake_rows = [
            (_sock.AF_INET, _sock.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
            (_sock.AF_INET, _sock.SOCK_STREAM, 6, "", ("198.18.0.12", 443)),
            (_sock.AF_INET, _sock.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (_sock.AF_INET6, _sock.SOCK_STREAM, 6, "", ("fc00::1234", 443)),
            (_sock.AF_INET6, _sock.SOCK_STREAM, 6, "", ("2606:2800:220:1::1", 443)),
        ]
        with patch.object(c1_redirects.socket, "getaddrinfo", return_value=fake_rows):
            pins = c1_redirects.public_addresses("canvas.example.edu")
        ips = [ip for _, ip in pins]
        self.assertNotIn("127.0.0.1", ips)
        self.assertIn("198.18.0.12", ips)
        self.assertIn("fc00::1234", ips)
        self.assertEqual(pins[0][0], _sock.AF_INET)
        self.assertEqual(pins[1][0], _sock.AF_INET6)

        with patch.object(platform_compat.urllib.request, "getproxies", return_value={"no": "localhost,127.0.0.1"}), \
             patch.object(platform_compat.urllib.request, "proxy_bypass", return_value=False), \
             patch.object(platform_compat.urllib.request, "getproxies_registry", return_value={"https": "http://127.0.0.1:7890"}, create=True), \
             patch.object(platform_compat.urllib.request, "getproxies_macosx_sysconf", return_value={"https": "http://127.0.0.1:7890"}, create=True):
            proxies = platform_compat.safe_http_proxies("https://canvas.example.edu")
            self.assertEqual(proxies.get("https"), "http://127.0.0.1:7890")

        import importlib.util
        spec = importlib.util.spec_from_file_location("win_desktop_app_bypass", str(REPO / "windows" / "desktop_app.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with patch.dict(os.environ, {"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": "--proxy-bypass-list=<-loopback>;*.corp.local --lang=zh-CN"}, clear=False):
            mod._ensure_webview2_loopback_bypass()
            merged = os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]
            self.assertNotIn("<-loopback>", merged)
            self.assertIn("127.0.0.1", merged)
            self.assertIn("localhost", merged)
            self.assertIn("*.corp.local", merged)

    def test_v61021_pdf_bom_recovered_ext_backup_hash_uri_and_stable_ics_uid(self):
        """验证 PDF BOM 魔数兼容、recovered 保留扩展名、含 # 目录备份只读 URI 及日历稳定 UID。"""
        import desktop_files, backup, calendar_export
        self.assertTrue(desktop_files.DesktopDownload._is_valid_pdf_prefix(b"\xef\xbb\xbf\r\n%PDF-1.7"))
        self.assertFalse(desktop_files.DesktopDownload._is_valid_pdf_prefix(b"<html>login</html>"))
        rec = desktop_files.DesktopDownload._recovered_target(Path("/tmp/slides.pdf"), lambda p, n, **_: p / n, 12345)
        self.assertTrue(rec.name.endswith(".pdf"))
        self.assertIn(".recovered-12345.pdf", rec.name)

        with tempfile.TemporaryDirectory() as td:
            tricky = Path(td) / "folder#1" / "db.sqlite3"
            tricky.parent.mkdir(parents=True)
            import sqlite3
            c = sqlite3.connect(str(tricky))
            c.execute("CREATE TABLE t(x INT)")
            c.commit(); c.close()
            self.assertEqual(backup.database_check(tricky), "ok")

        t1 = [{"key": "a1", "title": "HW1", "course": "CS101", "kind": "assignment", "source_due_at": "2026-12-10T10:00:00Z"}]
        t2 = [{"key": "a1", "title": "HW1", "course": "CS101", "kind": "assignment", "source_due_at": "2026-12-12T10:00:00Z"}]
        ics1 = calendar_export.export_ics_bytes({"tasks": t1}, mode="official").decode("utf-8")
        ics2 = calendar_export.export_ics_bytes({"tasks": t2}, mode="official").decode("utf-8")
        uid1 = next(ln for ln in ics1.splitlines() if ln.startswith("UID:"))
        uid2 = next(ln for ln in ics2.splitlines() if ln.startswith("UID:"))
        self.assertEqual(uid1, uid2)

    def test_v61022_storage_location_migration_and_macos_updater_order(self):
        """验证自定义存储位置校验、自动追加 CampusKeep、SQLite WAL 一致性迁移、原目录保留及 macOS 更新先退宿主顺序。"""
        import sqlite3
        import storage_location
        import app_updater

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            default_ch = root / "DefaultChannel"
            default_ch.mkdir()
            cur_base = root / "CurrentBase"
            (cur_base / "data" / "courses" / "CS101").mkdir(parents=True)
            (cur_base / "recordings").mkdir(parents=True)
            (cur_base / "data" / "courses" / "CS101" / "lec1.pdf").write_bytes(b"%PDF-1.7\nhello")
            (cur_base / "channel.json").write_text(json.dumps({"version": 1, "channel": "stable"}), encoding="utf-8")
            (cur_base / "config.json").write_text(
                json.dumps({"data_root": str(cur_base / "data"), "recordings_root": str(cur_base / "recordings")}),
                encoding="utf-8",
            )
            # 创建 WAL 模式 SQLite 数据库，确认在线 backup 迁移后数据完整可读
            db_path = cur_base / "data" / "workbench.sqlite3"
            conn = sqlite3.connect(str(db_path))
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE items(id INT PRIMARY KEY, title TEXT)")
            conn.execute("INSERT INTO items VALUES (1, 'HW1')")
            conn.commit()
            conn.close()

            # 1. 非空无关目录自动落到 <选定>/CampusKeep
            unrelated = root / "MyFiles"
            unrelated.mkdir()
            (unrelated / "other.txt").write_text("keep", encoding="utf-8")
            norm = storage_location.validate_and_normalize_target(str(unrelated), cur_base)
            self.assertEqual(norm, unrelated / "CampusKeep")

            # 2. 禁止当前目录自身、嵌套目录与系统根目录
            with self.assertRaises(ValueError) as ctx:
                storage_location.validate_and_normalize_target(str(cur_base), cur_base)
            self.assertEqual(str(ctx.exception), "storage_path_unchanged")
            with self.assertRaises(ValueError) as ctx:
                storage_location.validate_and_normalize_target(str(cur_base / "sub"), cur_base)
            self.assertEqual(str(ctx.exception), "storage_path_nested")
            bad_sys = "C:\\Windows" if sys.platform == "win32" else "/Applications"
            with self.assertRaises(ValueError) as ctx:
                storage_location.validate_and_normalize_target(bad_sys, cur_base)
            self.assertEqual(str(ctx.exception), "storage_path_forbidden")

            # 3. 真实迁移：复制文件 + SQLite 一致性备份 + 重写 config.json + 写指针 + 保留原目录
            wb = types.SimpleNamespace(root=cur_base / "data", lock=threading.RLock())
            target_dir = root / "NewDrive" / "CampusKeep"
            with patch.object(storage_location, "default_channel_root", return_value=default_ch):
                res = storage_location.relocate_storage(wb, str(target_dir), migrate_existing=True)
                self.assertTrue(res["ok"])
                self.assertTrue(res["needs_restart"])
                self.assertEqual(Path(res["target_dir"]), target_dir)
                self.assertEqual((target_dir / "data" / "courses" / "CS101" / "lec1.pdf").read_bytes(), b"%PDF-1.7\nhello")
                # 原目录原封不动保留作安全备份
                self.assertTrue((cur_base / "data" / "courses" / "CS101" / "lec1.pdf").is_file())
                # config.json 路径已重写为新目录
                new_cfg = json.loads((target_dir / "config.json").read_text(encoding="utf-8"))
                self.assertEqual(new_cfg["data_root"], str(target_dir / "data"))
                self.assertEqual(new_cfg["recordings_root"], str(target_dir / "recordings"))
                # SQLite 数据库完整可读
                c2 = sqlite3.connect(str(target_dir / "data" / "workbench.sqlite3"))
                self.assertEqual(c2.execute("SELECT title FROM items WHERE id=1").fetchone(), ("HW1",))
                c2.close()
                # 指针已持久写入并可回读
                self.assertEqual(storage_location.read_saved_custom_base_dir(), target_dir)
                # Windows 启动器能优先从 storage-location.json 解析该自定义目录
                import importlib.util
                spec = importlib.util.spec_from_file_location("win_desktop_app_storage", str(REPO / "windows" / "desktop_app.py"))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                with patch.dict(os.environ, {"CAMPUSKEEP_BASE_DIR": ""}, clear=False):
                    resolved, is_custom = mod._resolve_windows_base_dir("")
                    self.assertTrue(is_custom)
                    self.assertEqual(resolved, target_dir)
                os.environ.pop("CAMPUSKEEP_BASE_DIR", None)
                # 清理全局 pending 状态以免污染其他用例
                storage_location._PENDING_TARGET["dir"] = None

        # 4. 验证 macOS 更新脚本先只杀 HOST_PID 等其退出后再兜底清理 SVC_PID
        script = app_updater.build_macos_apply_script("/Applications/CampusKeep.app", "/tmp/staged/CampusKeep.app", 1111, 2222, "/tmp/cleanup")
        pos_host_term = script.find('kill -TERM "$HOST_PID"')
        pos_host_wait = script.find('if ! kill -0 "$HOST_PID"')
        pos_svc_term = script.find('kill -TERM "$SVC_PID"')
        self.assertGreater(pos_host_term, 0)
        self.assertGreater(pos_host_wait, pos_host_term)
        self.assertGreater(pos_svc_term, pos_host_wait)

    def test_v61023_cloud_readable_courses_proxy_and_beginner_ui(self):
        """验证云盘人类可读课程目录、大数据集图片剥离、rclone 代理与 NO_PROXY 回环豁免及零基础前端引导。"""
        import sqlite3
        import bridge_runtime
        import sync as sync_mod

        # 1. bridge_runtime._environment 过滤 socks5 并强制回环绕过代理（保护 OAuth 127.0.0.1:53682）
        with patch.object(bridge_runtime, "safe_http_proxies", return_value={"https": "http://127.0.0.1:7890"}), \
             patch.dict(os.environ, {"NO_PROXY": "corp.local"}, clear=False):
            env = bridge_runtime._environment()
            self.assertEqual(env.get("HTTPS_PROXY"), "http://127.0.0.1:7890")
            self.assertIn("127.0.0.1", env.get("NO_PROXY", ""))
            self.assertIn("localhost", env.get("NO_PROXY", ""))
            self.assertIn("corp.local", env.get("NO_PROXY", ""))

        # 2. _build_readable_courses 按真实课名 + 官方文件夹整理 PDF，且 >30 张数据集图片剥离到说明文件
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            root = base / "data"
            mirror = base / "mirror"
            root.mkdir()
            mirror.mkdir()

            import hashlib
            import local_files

            def _obj_row(kind, scope, oid, body_dict):
                raw = json.dumps(body_dict)
                return (kind, scope, str(oid), hashlib.sha256(raw.encode("utf-8")).hexdigest(), "active", "2026-11-01T00:00:00Z", "2026-12-01T00:00:00Z", raw)

            pdf_body = {"id": 1, "display_name": "Week1_Slides.pdf", "filename": "Week1_Slides.pdf", "folder_id": 501, "updated_at": "2026-12-01T00:00:00Z", "size": 16}
            rev_pdf = local_files.version(pdf_body)
            pdf_rel = f"courses/course_101/files/1/{rev_pdf}/Week1_Slides.pdf"
            pdf_file = root / pdf_rel
            pdf_file.parent.mkdir(parents=True)
            pdf_file.write_bytes(b"%PDF-1.7\nlecture1")

            # 创建 35 张合成数据集图片
            img_rows = []
            for i in range(35):
                fid = 100 + i
                ibody = {"id": fid, "display_name": f"img_{i}.png", "filename": f"img_{i}.png", "folder_id": 501, "updated_at": "2026-12-01T00:00:00Z", "size": 9}
                irev = local_files.version(ibody)
                irel = f"courses/course_101/files/{fid}/{irev}/img_{i}.png"
                ip = root / irel
                ip.parent.mkdir(parents=True)
                ip.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes([i]))
                img_rows.append((fid, ibody, irev, str(ip), sync_mod.file_digest(ip)))

            db = root / "history.sqlite3"
            conn = sqlite3.connect(str(db))
            conn.execute("CREATE TABLE objects(kind TEXT, scope TEXT, id TEXT, hash TEXT, state TEXT, first_seen TEXT, last_seen TEXT, body TEXT)")
            conn.execute("CREATE TABLE downloads(scope TEXT, id TEXT, version TEXT, path TEXT, hash TEXT, size INTEGER, downloaded_at TEXT)")
            conn.execute(
                "INSERT INTO objects VALUES (?,?,?,?,?,?,?,?)",
                _obj_row("known_courses", "account", "101", {"id": 101, "course_code": "202609BECO011", "name": "BECO011 Economics for Business"}),
            )
            conn.execute(
                "INSERT INTO objects VALUES (?,?,?,?,?,?,?,?)",
                _obj_row("folders", "course_101", "500", {"id": 500, "name": "course files", "parent_folder_id": None, "context_type": "Course", "context_id": 101}),
            )
            conn.execute(
                "INSERT INTO objects VALUES (?,?,?,?,?,?,?,?)",
                _obj_row("folders", "course_101", "501", {"id": 501, "name": "Lecture Notes", "parent_folder_id": 500, "context_type": "Course", "context_id": 101}),
            )
            conn.execute("INSERT INTO objects VALUES (?,?,?,?,?,?,?,?)", _obj_row("files", "course_101", "1", pdf_body))
            conn.execute("INSERT INTO downloads VALUES ('course_101','1',?,?,?,16,'2026-12-01T00:00:00Z')", (rev_pdf, str(pdf_file), sync_mod.file_digest(pdf_file)))
            for fid, ibody, irev, ipath, idig in img_rows:
                conn.execute("INSERT INTO objects VALUES (?,?,?,?,?,?,?,?)", _obj_row("files", "course_101", fid, ibody))
                conn.execute("INSERT INTO downloads VALUES ('course_101',?,?,?,?,9,'2026-12-01T00:00:00Z')", (str(fid), irev, ipath, idig))
            conn.commit()
            conn.close()

            count = sync_mod._build_readable_courses(root, mirror)
            self.assertEqual(count, 2)  # 1 份 PDF + 1 份图片数据集说明（35 张图不淹没讲义目录）
            readable_pdf = mirror / "我的课程" / "BECO011 Economics for Business" / "Lecture Notes" / "Week1_Slides.pdf"
            self.assertTrue(readable_pdf.is_file())
            self.assertEqual(readable_pdf.read_bytes(), b"%PDF-1.7\nlecture1")
            note = mirror / "我的课程" / "BECO011 Economics for Business" / "图片与数据集说明.txt"
            self.assertTrue(note.is_file())
            self.assertIn("35", note.read_text(encoding="utf-8"))
            self.assertTrue((mirror / "点我先看-怎么用这些课件.txt").is_file())

        # 3. 验证前端零基础云盘引导、rclone 授权前说明弹窗与学校邮件转发小贴士均已接入
        js = (REPO / "src" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function openCloudOAuthPrepModal(", js)
        self.assertIn("data-confirm-quick-oauth", js)
        self.assertIn("school-email-tip-section", js)
        self.assertTrue((REPO / "docs" / "school-email-to-ai.md").is_file())

    def test_v61024_perf_compact_state_live_status_and_updater_redirect_fallback(self):
        """验证紧凑状态视图瘦身性能预算、轻量轮询路由、乐观更新与 GitHub 403 限流 302 兜底。"""
        import urllib.error
        import workbench_server
        import app_updater

        big_view = {
            "activities": [{
                "key": "a1", "title": "Notice", "read": False,
                "source_confirmation": {"big": "x" * 600},
                "action_steps": [{"step": "y" * 500}],
                "work_entry": {"original_text": "Keep me", "submission": {"submission_types": ["online_upload"], "extra_junk": "z" * 1000}, "raw_html": "h" * 2000},
            }],
            "tasks": [{
                "key": "t1", "title": "HW1", "status": "todo",
                "canvas_status": {"state": "unsubmitted"},
                "source_confirmation": {"big": "x" * 600},
                "work_entry": {"original_text": "Submit PDF", "submission": {"group_category_id": None}},
            }],
            "news": [{"key": "a1", "events": "dup" * 500}],
            "news_timeline": [{"key": "a1", "events": "dup" * 500}],
            "decks": [{"key": "d1", "path": "/tmp/a.pdf", "source_confirmation": "x" * 500}],
            "local_files": {
                "status": "READY",
                "entries": [{"key": f"f{i}", "name": f"L{i}.pdf", "filename": f"L{i}.pdf", "status": "AVAILABLE", "note": "long bilingual note " * 8} for i in range(50)],
                "folders": [],
            },
        }
        raw_sz = len(json.dumps(big_view, ensure_ascii=False).encode("utf-8"))
        compact = workbench_server.compact_state_view(big_view)
        compact_sz = len(json.dumps(compact, ensure_ascii=False).encode("utf-8"))
        self.assertLess(compact_sz, raw_sz * 0.45)
        self.assertNotIn("news", compact)
        self.assertNotIn("news_timeline", compact)
        self.assertNotIn("decks", compact)
        self.assertEqual(compact["tasks"][0]["work_entry"]["original_text"], "Submit PDF")
        self.assertEqual(compact["activities"][0]["work_entry"]["submission"]["submission_types"], ["online_upload"])
        self.assertNotIn("note", compact["local_files"]["entries"][0])
        self.assertNotIn("filename", compact["local_files"]["entries"][0])

        # 验证 /api/live-status 白名单与前端乐观更新接入
        ws_src = (REPO / "src" / "workbench_server.py").read_text(encoding="utf-8")
        self.assertIn("'/api/live-status'", ws_src)
        js = (REPO / "src" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("/api/state?view=compact", js)
        self.assertIn("/api/live-status", js)
        self.assertIn("t.personal_revision = res.personal_revision", js)

        # 验证 GitHub API 403 限流时自动回退网页 302 跳转并校验 SHA256SUMS
        with tempfile.TemporaryDirectory() as td:
            wb = types.SimpleNamespace(root=Path(td), store=types.SimpleNamespace(setting=lambda k, d=None: d, set_setting=lambda k, v: None), lock=threading.RLock())
            up = app_updater.AppUpdater(wb, allow_network_ctx=lambda: None, launch_guard_setter=lambda *_: None)

            class FakeResp:
                def __init__(self, url, body=b""):
                    self._url = url
                    self._body = body
                def geturl(self):
                    return self._url
                def read(self):
                    return self._body
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return False

            asset = app_updater.expected_asset_name() or "CampusKeep-macOS-arm64.zip"
            sha_hex = "a" * 64

            def fake_open(req, timeout=15):
                u = req.full_url
                if "api.github.com" in u:
                    raise urllib.error.HTTPError(u, 403, "rate limit", {}, None)
                if u.endswith("/releases/latest"):
                    return FakeResp("https://github.com/537Lab/campuskeep/releases/tag/v6.10.99")
                if u.endswith("/SHA256SUMS.txt"):
                    return FakeResp(u, f"{sha_hex}  {asset}\n".encode("utf-8"))
                raise AssertionError(f"Unexpected URL: {u}")

            fake_opener = types.SimpleNamespace(open=fake_open)
            with patch("urllib.request.build_opener", return_value=fake_opener):
                info = up._fetch_latest_release()
            self.assertEqual(info["latest_version"], "6.10.99")
            self.assertEqual(info["sha256"], sha_hex)
            self.assertIn("/releases/download/v6.10.99/", info["download_url"])

    def test_v61025_xingchi_review_p1_fixes(self):
        """回归验证星驰 4 路异构审查抓出的 P1/P2 修复：符号链接嵌套拦截、非空目标库防覆盖、Windows 重启清环境变量、按 key 串行乐观更新。"""
        import storage_location
        import app_updater

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cur = root / "Current"
            (cur / "data").mkdir(parents=True)

            # 1. 符号链接指向当前目录内部时必须被 realpath 嵌套拦截
            if sys.platform != "win32":
                alias = root / "AliasToCur"
                alias.symlink_to(cur)
                with self.assertRaises(ValueError) as ctx:
                    storage_location.validate_and_normalize_target(str(alias / "sub"), cur)
                self.assertEqual(str(ctx.exception), "storage_path_nested")

            # 2. 迁移模式下目标已含 workbench.sqlite3 时必须拒绝覆盖
            occupied = root / "OtherCK"
            (occupied / "data").mkdir(parents=True)
            (occupied / "data" / "workbench.sqlite3").write_bytes(b"SQLite format 3\x00")
            wb = types.SimpleNamespace(root=cur / "data", lock=threading.RLock())
            with patch.object(storage_location, "default_channel_root", return_value=root / "DefaultCh"):
                with self.assertRaises(ValueError) as ctx2:
                    storage_location.relocate_storage(wb, str(occupied), migrate_existing=True)
            self.assertEqual(str(ctx2.exception), "storage_target_has_existing_data")

        # 3. 验证 Windows 重启脚本清理继承环境变量
        sl_src = (REPO / "src" / "storage_location.py").read_text(encoding="utf-8")
        self.assertIn("Remove-Item Env:CAMPUSKEEP_BASE_DIR", sl_src)

        # 4. 验证前端按 key 串行队列与最新序号回滚保护
        js = (REPO / "src" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("enqueueTaskSave(", js)
        self.assertIn("taskOpSeq.get(key) === mySeq", js)
        self.assertIn("S.desktop_sync.finished_at !== prevDsAt", js)

    def test_v61026_holistic_ux_and_architecture_fixes(self):
        """回归验证 v6.10.26 双端整体体验与架构修复：撤销条自动关闭/可手动叉掉、冷启动异步扫盘、线程局部配置隔离、Windows 安全回滚与 macOS WKUIDelegate。"""
        import app_updater
        import settings
        import storage_location

        # 1. 验证 storage_snapshot 冷启动异步估算真正不阻塞：扫描被阻塞时立即返回 calculating=True，释放后后台落盘
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            data_dir = root / "data"
            data_dir.mkdir(parents=True)
            (data_dir / "sample.bin").write_bytes(b"x" * 2048)
            wb = types.SimpleNamespace(root=data_dir, lock=threading.RLock())
            with storage_location._STORAGE_STATE_LOCK:
                storage_location._SIZE_CACHE.update(root=None, ts=0.0, bytes=0)
            started = threading.Event()
            release = threading.Event()
            real_scan = storage_location._scan_dir_size

            def _slow_scan(p, max_files=None):
                if max_files is not None:
                    started.set()
                    release.wait(timeout=3.0)
                return real_scan(p, max_files=max_files)

            with patch.object(storage_location, "default_channel_root", return_value=root), \
                 patch.object(storage_location, "_scan_dir_size", side_effect=_slow_scan):
                snap1 = storage_location.storage_snapshot(wb)
                self.assertTrue(snap1["used_bytes_calculating"])
                self.assertTrue(started.wait(timeout=2.0), "后台扫描线程应已启动")
                release.set()
                worker = storage_location._SIZE_WORKER
                if worker is not None:
                    worker.join(timeout=3.0)
                snap2 = storage_location.storage_snapshot(wb)
            self.assertFalse(snap2["used_bytes_calculating"])
            self.assertGreaterEqual(snap2["used_bytes"], 2048)
            self.assertGreaterEqual(storage_location._dir_size_bounded(data_dir, use_cache=False), 2048)

        # 2. 验证 settings.override_config 线程隔离、支持嵌套且异常后完整恢复
        fake_cfg = {"canvas_url": "https://canvas.example.edu", "data_root": "/tmp/ck-a"}
        fake_cfg_inner = {"canvas_url": "https://canvas.example.edu", "data_root": "/tmp/ck-b"}
        other_thread_saw_override = []

        def _probe_other_thread():
            other_thread_saw_override.append(getattr(settings._CONFIG_LOCAL, "config", None))

        with settings.override_config(fake_cfg):
            self.assertEqual(settings.load_config()["data_root"], "/tmp/ck-a")
            t = threading.Thread(target=_probe_other_thread)
            t.start()
            t.join()
            self.assertEqual(other_thread_saw_override, [None])
            try:
                with settings.override_config(fake_cfg_inner):
                    self.assertEqual(settings.load_config()["data_root"], "/tmp/ck-b")
                    raise RuntimeError("boom")
            except RuntimeError:
                pass
            self.assertEqual(settings.load_config()["data_root"], "/tmp/ck-a")
        self.assertIsNone(getattr(settings._CONFIG_LOCAL, "config", None))

        # 3. 验证 Windows 更新回滚脚本仅恢复 $movedUnits，避免误删未备份目标
        ps = app_updater.build_windows_apply_script(
            Path("C:/Apps/CampusKeep"), Path("C:/Temp/staging"),
            "CampusKeep.exe", 1234, Path("C:/Temp/cleanup"),
        )
        self.assertIn("$movedUnits = @()", ps)
        self.assertIn("foreach ($unit in $movedUnits)", ps)

        # 4. 验证前端撤销条自动收起/手动关闭、IME 与输入焦点保护、更新横幅分阶段关闭与文件渐进展开
        js = (REPO / "src" / "web" / "app.js").read_text(encoding="utf-8")
        for token in (
            "dismiss-undo-action",
            "singleUndoTimer",
            "isComposing",
            "dismissedUpdateKey",
            "files-load-more-btn",
            "typeof getComputedStyle === 'function'",
        ):
            self.assertIn(token, js)

        # 5. 验证 macOS DesktopHost 实现 WKUIDelegate 与 hashchange 路由同步
        swift = (REPO / "macos" / "DesktopHost.swift").read_text(encoding="utf-8")
        self.assertIn("WKUIDelegate", swift)
        self.assertIn("createWebViewWith", swift)
        self.assertIn("hashchange", swift)


if __name__ == "__main__":
    unittest.main()
