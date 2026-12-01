"""回归测试：确保 macOS 发版工作流永远构建自包含稳定包，且支持 /Applications 标准安装目录。"""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class MacOSReleasePackagingTest(unittest.TestCase):
    def test_release_workflow_builds_and_smokes_self_contained_macos_bundle(self):
        workflow = (REPO / ".github/workflows/release-cross-platform.yml").read_text(encoding="utf-8")
        # 绝不允许 macOS 发版退回裸跑 build_native.py 产生缺少 ServiceManifest.json 的空壳 .app
        self.assertNotIn("python build_native.py --output dist/macos/CampusKeep.app", workflow)
        self.assertIn("python tools/develop.py build-stable", workflow)
        self.assertIn("python tools/develop.py verify --app dist/stable/CampusKeep.app", workflow)
        self.assertIn("ServiceManifest.json", workflow)
        self.assertIn("PythonRuntime.json", workflow)
        self.assertIn("python/bin/python3.13", workflow)
        self.assertIn("/Applications/CampusKeep.app", workflow)
        self.assertIn("MACOS_RELEASE_SMOKE_PASS", workflow)

    def test_local_service_allows_standard_macos_applications_directory(self):
        swift = (REPO / "macos/LocalService.swift").read_text(encoding="utf-8")
        self.assertIn('ancestor=="/Applications"', swift)
        self.assertIn("parent.st_gid==80", swift)
        self.assertIn("parent.st_mode & 0o002 == 0", swift)
        self.assertIn("Darwin.realpath(path, nil)", swift)
        self.assertIn("Self.canonicalPath(resources.path)", swift)
        self.assertIn("Self.canonicalPath(rawImage)", swift)
        m = re.search(r"sealDeadline\s*=\s*Date\(\)\.addingTimeInterval\(DesktopProfile\.offlineRC\s*\?\s*(\d+)", swift)
        self.assertIsNotNone(m)
        self.assertGreaterEqual(int(m.group(1)), 15)

    def test_desktop_host_surfaces_diagnostic_code_on_connection_error(self):
        swift = (REPO / "macos/DesktopHost.swift").read_text(encoding="utf-8")
        self.assertIn("showConnectionError(code)", swift)
        self.assertIn("诊断码 / Code:", swift)
        recheck = swift.split("private func recheckService(refresh:Bool=false) {", 1)[1].split(
            "func validateMenuItem", 1)[0]
        # 关闭窗口不记录唤醒；未加载页面仍先保留修订，但不能探测或启动服务。
        closed_guard = recheck.index("guard !windowClosed else {return}")
        wake_revision = recheck.index("if refresh {serviceNeedsRefresh=true;serviceRefreshRevision += 1}")
        loaded_guard = recheck.index("guard hasLoadedPage else {return}")
        inflight_guard = recheck.index("guard connectionDeadline == nil,!localService.isChecking,")
        probe = recheck.index("localService.connect(allowStart:false)")
        self.assertLess(closed_guard, wake_revision)
        self.assertLess(wake_revision, loaded_guard)
        self.assertLess(loaded_guard, inflight_guard)
        self.assertLess(inflight_guard, probe)
        self.assertIn("!pageRecoveryInFlight,serviceRecheckInFlight == nil else {return}", recheck)

    def test_local_service_waits_for_cold_start_pending_in_stable_builds(self):
        swift = (REPO / "macos/LocalService.swift").read_text(encoding="utf-8")
        # 正式版冷启动期间 TCP 已绑定但 Python 尚在加载（pending=true）绝不可在 1.5s 误杀子进程
        self.assertIn("return running && beforeDeadline && (absent || pending)", swift)
        self.assertIn("/AppTranslocation/", swift)

    def test_public_release_includes_macos_build_configs_and_tools(self):
        import sys
        sys.path.insert(0, str(REPO / "tools"))
        from release_audit import public_path
        for rel in ("config/channels.json", "config/python-runtime.json", "tools/develop.py", "tools/bundle_python.py", "build_native.py"):
            self.assertTrue(public_path(rel), f"missing from public export: {rel}")

    def test_workbench_server_has_parent_watchdog_and_orphan_reclaim(self):
        src = (REPO / "src/workbench_server.py").read_text(encoding="utf-8")
        self.assertIn("def _reclaim_orphan_writer", src)
        self.assertIn("def _start_parent_watchdog", src)
        self.assertIn("_start_parent_watchdog(server, os.getppid())", src)


if __name__ == "__main__":
    unittest.main()
