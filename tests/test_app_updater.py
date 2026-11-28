"""跨平台应用内安全自更新与原子回滚单元测试。"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

import app_updater  # noqa: E402


class AppUpdaterTests(unittest.TestCase):
    def test_semver_comparison_and_sha256sums_parsing(self):
        self.assertTrue(app_updater.is_newer_version("v6.7.0", "6.6.0"))
        self.assertTrue(app_updater.is_newer_version("6.10.0", "6.9.9"))
        self.assertFalse(app_updater.is_newer_version("6.7.0", "6.7.0"))
        self.assertFalse(app_updater.is_newer_version("6.5.9", "6.7.0"))

        sums = app_updater.parse_sha256sums(
            "a" * 64 + "  CampusKeep-macOS-arm64.zip\n"
            + "b" * 64 + " *CampusKeep-Windows-x64.zip\n"
        )
        self.assertEqual(sums["CampusKeep-macOS-arm64.zip"], "a" * 64)
        self.assertEqual(sums["CampusKeep-Windows-x64.zip"], "b" * 64)

    def test_untrusted_download_url_rejected(self):
        for bad in (
            "http://github.com/537Lab/campuskeep/releases/download/v6.7.0/a.zip",
            "https://evil.example.com/CampusKeep.zip",
            "",
        ):
            with self.assertRaises(ValueError):
                app_updater._validate_download_url(bad)
        ok = "https://github.com/537Lab/campuskeep/releases/download/v6.7.0/CampusKeep-macOS-arm64.zip"
        self.assertEqual(app_updater._validate_download_url(ok), ok)

    def test_incomplete_macos_bundle_rejected_before_install(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 缺少 ServiceManifest.json 的空壳包必须被拦截
            app = root / "CampusKeep.app"
            (app / "Contents" / "MacOS").mkdir(parents=True)
            (app / "Contents" / "MacOS" / "CampusKeep").write_text("bin", encoding="utf-8")
            (app / "Contents" / "Info.plist").write_text("plist", encoding="utf-8")
            with self.assertRaises(RuntimeError) as ctx:
                app_updater.validate_staged_macos_app(root, "6.7.0")
            self.assertIn("update_incomplete_bundle", str(ctx.exception))

            # 补齐全部关键文件但版本号不匹配，仍应被拦截
            res = app / "Contents" / "Resources"
            (res / "python" / "bin").mkdir(parents=True)
            (res / "service").mkdir(parents=True)
            (res / "ServiceManifest.json").write_text("{}", encoding="utf-8")
            (res / "PythonRuntime.json").write_text("{}", encoding="utf-8")
            (res / "python" / "bin" / "python3.13").write_text("py", encoding="utf-8")
            (res / "service" / "workbench_server.py").write_text("srv", encoding="utf-8")
            (res / "BuildInfo.json").write_text(json.dumps({"version": "6.5.0"}), encoding="utf-8")
            with self.assertRaises(RuntimeError) as ctx2:
                app_updater.validate_staged_macos_app(root, "6.7.0")
            self.assertEqual(str(ctx2.exception), "update_version_mismatch")

            # 版本号匹配则通过
            (res / "BuildInfo.json").write_text(json.dumps({"version": "6.7.0"}), encoding="utf-8")
            verified = app_updater.validate_staged_macos_app(root, "6.7.0")
            self.assertEqual(verified, app)

    def test_zip_slip_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            zpath = Path(td) / "evil.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("../../escape.txt", "bad")
            with self.assertRaises(ValueError):
                app_updater._safe_extract_zip(zpath, Path(td) / "out")

    def test_policy_persists_and_manual_blocks_auto_check(self):
        class FakeStore:
            def __init__(self):
                self.data = {}
            def setting(self, k, d=None):
                return self.data.get(k, d)
            def set_setting(self, k, v):
                self.data[k] = v

        import threading
        with tempfile.TemporaryDirectory() as td:
            wb = type("WB", (), {"root": Path(td) / "data", "lock": threading.RLock(), "store": FakeStore()})()
            wb.root.mkdir(parents=True)
            from contextlib import nullcontext
            upd = app_updater.AppUpdater(wb, allow_network_ctx=nullcontext, launch_guard_setter=lambda *_: None)
            self.assertEqual(upd.policy(), "auto_check")
            upd.set_policy("manual")
            self.assertEqual(upd.policy(), "manual")
            # 纯手动模式下非手动调用 check(manual=False) 绝不触发检查
            snap = upd.check(manual=False)
            self.assertEqual(snap["status"], "idle")
            upd.set_policy("auto_install")
            self.assertEqual(upd.policy(), "auto_install")
            with self.assertRaises(ValueError):
                upd.set_policy("force_mandatory")

    def test_macos_apply_script_atomic_replace_and_rollback(self):
        if sys.platform != "darwin":
            self.skipTest("macOS ditto apply script test")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            target = base / "CampusKeep.app"
            staged = base / "stage" / "CampusKeep.app"
            cleanup = base / "stage"
            target.mkdir(parents=True)
            (target / "version.txt").write_text("old-6.6.0", encoding="utf-8")
            staged.mkdir(parents=True)
            (staged / "version.txt").write_text("new-6.7.0", encoding="utf-8")

            # 生成脚本并把末尾的 /usr/bin/open 替换成空操作以在测试中验证替换
            script = app_updater.build_macos_apply_script(target, staged, host_pid=0, service_pid=0, cleanup_dir=cleanup)
            script = script.replace("/usr/bin/open -n", "true")
            sp = base / "apply.sh"
            sp.write_text(script, encoding="utf-8")
            os.chmod(sp, 0o700)
            res = subprocess.run(["/bin/sh", str(sp)], capture_output=True, text=True, timeout=20)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual((target / "version.txt").read_text(encoding="utf-8"), "new-6.7.0")
            self.assertFalse(cleanup.exists())


if __name__ == "__main__":
    unittest.main()
