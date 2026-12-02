"""更新助手在新版本地服务未就绪时必须回滚；并守护 CRLF 锚点匹配。"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import plistlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from unittest import mock
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import app_updater  # noqa: E402


class AppUpdaterRollbackReadyTests(unittest.TestCase):
    def _run_macos_script(self, ready=True, *, identity=None, target_version=None,
                          plist_version=None):
        """在非 macOS 主机用本地命令桩执行生成的 POSIX 更新脚本。"""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        td = temporary.name
        root = Path(td)
        target = root / "CampusKeep.app"
        staged = root / "stage" / "CampusKeep.app"
        cleanup = root / "stage"
        target.mkdir(parents=True)
        (target / "version.txt").write_text("old", encoding="utf-8")
        staged.mkdir(parents=True)
        (staged / "version.txt").write_text("new", encoding="utf-8")
        cleanup.mkdir(exist_ok=True)
        if plist_version is not None:
            (staged / "Contents").mkdir()
            with (staged / "Contents" / "Info.plist").open("wb") as info:
                plistlib.dump({"CFBundleShortVersionString": plist_version}, info)

        payload = identity if identity is not None else {"root_identity": "a" * 64}
        requests = []

        class IdentityHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200 if ready else 503)
                self.end_headers()
                # Deliberately preserve whitespace and arbitrary key ordering.
                self.wfile.write(json.dumps(payload, indent=2).encode())

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), IdentityHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)

        shims = root / "shims"
        shims.mkdir()
        commands = {
            "ditto": "#!/bin/sh\ncp -R \"$1\" \"$2\"\n",
            "xattr": "#!/bin/sh\nexit 0\n",
            "open": "#!/bin/sh\nexit 0\n",
            "pkill": "#!/bin/sh\nexit 0\n",

        }
        for name, contents in commands.items():
            path = shims / name
            path.write_text(contents, encoding="utf-8")
            path.chmod(0o700)

        expected_identity = "a" * 64
        script = app_updater.build_macos_apply_script(
            target_app=target,
            staged_app=staged,
            host_pid=0,
            service_pid=0,
            cleanup_dir=cleanup,
            readiness_ports=(server.server_port,),
            expected_root_identity=expected_identity,
            readiness_timeout=1,
            **({"target_version": target_version} if target_version is not None else {}),
        )
        # Route only platform-specific utilities through local deterministic test doubles.
        for command in ("ditto", "xattr", "open", "pkill"):
            script = script.replace(f"/usr/bin/{command}", str(shims / command))
        script_path = root / "apply.sh"
        script_path.write_text(script, encoding="utf-8")
        script_path.chmod(0o700)
        result = subprocess.run(
            ["/bin/sh", str(script_path)],
            cwd=str(root),
            env={**os.environ, "PATH": str(shims) + os.pathsep + os.environ.get("PATH", "")},
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=12,
        )
        self.assertTrue(requests, "必须实际请求本地身份端点")
        self.assertEqual(set(requests), {"/api/identity"})
        return result, target, cleanup

    def test_macos_timeout_log_uses_literal_duration(self):
        for timeout in (1, 2, 30, 120):
            with self.subTest(timeout=timeout):
                script = app_updater.build_macos_apply_script(
                    target_app="/Applications/CampusKeep.app",
                    staged_app="/tmp/stage/CampusKeep.app",
                    host_pid=0,
                    service_pid=0,
                    cleanup_dir="/tmp/stage",
                    readiness_timeout=timeout,
                )
                for malformed in ("$1s", "$2s", "$30s"):
                    self.assertNotIn(malformed, script)
                self.assertNotRegex(script, r"\$\d+s\b")
                self.assertIn(f"timed out after {timeout}s", script)

    @unittest.skipUnless(sys.platform == "darwin", "macOS bash 更新脚本测试仅在 macOS 执行")
    def test_macos_readiness_failure_restores_old_app_and_success_cleans_backup(self):
        failed, target, cleanup = self._run_macos_script(ready=False)
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertEqual((target / "version.txt").read_text(encoding="utf-8"), "old")
        self.assertTrue(target.is_dir(), "超时后应自动恢复旧 .app")
        self.assertTrue(cleanup.exists(), "失败回滚不得清理暂存恢复材料")
        self.assertEqual(
            (cleanup / "CampusKeep.app" / "version.txt").read_text(encoding="utf-8"), "new"
        )
        log_path = cleanup.parent / f"apply_update_{os.getpid()}.log"
        self.assertTrue(log_path.is_file(), "失败回滚必须保留恢复日志")
        log = log_path.read_text(encoding="utf-8")
        self.assertIn("new local service readiness failed or timed out after 1s", log)
        self.assertIn("new application did not become ready; restoring old application", log)
        self.assertIn("rollback restored old application; backup contents returned to target", log)
        self.assertNotIn("unbound variable", failed.stderr)


        succeeded, target, cleanup = self._run_macos_script(ready=True)
        self.assertEqual(succeeded.returncode, 0, succeeded.stderr)
        self.assertEqual((target / "version.txt").read_text(encoding="utf-8"), "new")
        self.assertFalse(Path(str(target) + f".backup.{os.getpid()}").exists())
        self.assertFalse(cleanup.exists(), "就绪成功后应清理旧版备份和暂存目录")

    @unittest.skipUnless(sys.platform == "darwin", "macOS bash 更新脚本测试仅在 macOS 执行")
    def test_macos_old_service_version_times_out_and_retains_recovery_log(self):
        for reported in ("6.10.28", None, "6x10x29", "6.10.29-extra"):
            with self.subTest(reported=reported):
                identity = {"version": reported, "root_identity": "a" * 64}
                if reported is None:
                    del identity["version"]
                # No target_version argument: derive it from the actual staged bundle.
                result, target, cleanup = self._run_macos_script(
                    identity=identity, plist_version="6.10.29")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual((target / "version.txt").read_text(), "old")
                self.assertTrue(cleanup.exists())
                log = cleanup.parent / f"apply_update_{os.getpid()}.log"
                self.assertIn("timed out after 1s", log.read_text())
                self.assertIn("rollback restored old application", log.read_text())

    @unittest.skipUnless(sys.platform == "darwin", "macOS bash 更新脚本测试仅在 macOS 执行")
    def test_macos_target_version_ready_cleans_backup(self):
        for explicit in (None, "6.10.29"):
            with self.subTest(explicit=explicit):
                result, target, cleanup = self._run_macos_script(
                    identity={"version": "6.10.29", "root_identity": "a" * 64},
                    target_version=explicit,
                    plist_version="6.10.29" if explicit is None else "6.10.28")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((target / "version.txt").read_text(), "new")
                self.assertFalse(Path(f"{target}.backup.{os.getpid()}").exists())
                self.assertFalse(cleanup.exists())
                self.assertFalse((target.parent / f"apply_update_{os.getpid()}.log").exists())

    @unittest.skipUnless(sys.platform == "darwin", "macOS bash 更新脚本测试仅在 macOS 执行")
    def test_macos_matching_version_wrong_root_rolls_back(self):
        result, target, cleanup = self._run_macos_script(
            identity={"version": "6.10.29", "root_identity": "b" * 64},
            target_version="6.10.29")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual((target / "version.txt").read_text(), "old")
        self.assertTrue(cleanup.exists())

    def test_service_identity_exposes_version_without_private_values(self):
        import workbench_server
        identity = workbench_server.service_identity("/private/example", False)
        self.assertEqual(identity["version"], app_updater.settings.VERSION)
        self.assertIsInstance(identity["version"], str)
        self.assertEqual(identity["application"], "CampusKeep")
        self.assertNotIn("/private/example", json.dumps(identity))
        self.assertNotIn("token", identity)

    def test_macos_production_apply_passes_target_version(self):
        with tempfile.TemporaryDirectory() as td:
            updater = object.__new__(app_updater.AppUpdater)
            updater._lock = threading.Lock()
            updater._state = {"status": "ready"}
            updater._staged = {
                "version": "6.10.29", "staged_path": td + "/stage/CampusKeep.app",
                "cleanup_dir": td + "/stage",
                "target": {"supported": True, "path": td + "/CampusKeep.app"},
            }
            updater.private_dir = Path(td)
            updater.wb = type("WB", (), {"root": Path(td) / "data"})()
            updater.launch_guard_setter = mock.Mock()
            with mock.patch.object(app_updater.sys, "platform", "darwin"), \
                    mock.patch.object(app_updater, "build_macos_apply_script", return_value="#!/bin/sh\n") as build, \
                    mock.patch.object(app_updater.subprocess, "Popen"):
                updater.apply_staged()
            self.assertEqual(build.call_args.kwargs["target_version"], "6.10.29")
            self.assertRegex(build.call_args.kwargs["expected_root_identity"], r"^[0-9a-f]{64}$")

    def test_windows_readiness_rollback_order_and_local_probe_contract(self):
        target = r"C:\CampusKeep\O'Brien;$(Invoke-Expression 'bad')"
        script = app_updater.build_windows_apply_script(
            target_dir=target,
            staged_dir=r"C:\stage",
            exe_name="CampusKeep.exe",
            current_pid=123,
            cleanup_dir=r"C:\stage",
            readiness_path=r"C:\state\runtime.json",
            expected_version="6.10.29",
            expected_root_identity="a" * 64,
        )
        self.assertIn("$target = '" + target.replace("'", "''") + "'", script)
        self.assertIn("$request.Proxy = $null", script)
        self.assertIn('"http://127.0.0.1:$port/api/identity"', script)
        self.assertIn("$runtimePid -eq $process.Id", script)
        self.assertIn("$expectedVersion = '6.10.29'", script)
        self.assertIn("$expectedRootIdentity = '" + "a" * 64 + "'", script)
        self.assertIn("[string]$identity.application -ceq 'CampusKeep'", script)
        self.assertIn("[string]$identity.root_identity -ceq $rootIdentity", script)
        self.assertIn("[string]$runtime.root_identity -cne $rootIdentity", script)
        self.assertIn("[string]$identity.version -ceq $expectedVersion", script)
        self.assertIn("-not $process.HasExited", script)
        self.assertNotIn("$reportedMatch", script)

        rollback_check = script.index("if (-not (Test-NewInstanceReady $started))")
        rollback_call = script.index('$ok = Invoke-Rollback "new local service readiness failed or timed out"')
        success_log = script.index('Write-Log "update succeeded')
        backup_cleanup = script.index("Remove-Item -LiteralPath $backup -Recurse -Force", success_log)
        self.assertLess(rollback_check, rollback_call)
        self.assertLess(rollback_call, success_log)
        self.assertLess(success_log, backup_cleanup)
        self.assertIn("function Invoke-Rollback($reason)", script)
        self.assertIn("backup and stages retained", script)
        restore_copy = script.index(
            "Copy-Item -LiteralPath $savedUnit -Destination $restoreUnit -Recurse -Force -ErrorAction Stop"
        )
        restore_verify = script.index("Assert-RestoreCopy $savedUnit $restoreUnit", restore_copy)
        restore_replace = script.index(
            "Move-Item -LiteralPath $stagedUnit -Destination $targetUnit -ErrorAction Stop",
            restore_verify,
        )
        self.assertLess(restore_copy, restore_verify)
        self.assertLess(restore_verify, restore_replace)
        self.assertIn("[System.IO.File]::Replace($stagedUnit, $targetUnit, $failedUnit, $true)", script)
        self.assertIn("Assert-RestoreCopy (Join-Path $backup $unit) $targetUnit", script)
        self.assertIn("rollback restored managed units; backup retained", script)

    def test_theme_harness_matches_anchor_with_crlf_app_source(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "必需的 Node.js 不可用，不得跳过 CRLF 回归测试")
        source = r"""
const {scenario} = require('./tests/starfleet_r4_theme_harness.cjs');
(async () => {
  const receipt = await scenario(false, {crlfSource: true});
  console.log(JSON.stringify(receipt));
})().catch(error => { console.error(error.stack || error); process.exitCode = 1; });
"""
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in {"NODE_PATH", "NODE_OPTIONS"}}
        result = subprocess.run(
            [node, "-e", source],
            cwd=str(ROOT),
            env=env,
            text=True,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertTrue(receipt["crlfInput"], "应将 app.js 内存源码转换为 CRLF")
        self.assertEqual(receipt["status"], "PASS")
        self.assertTrue(all(check["pass"] for check in receipt["checks"]))


if __name__ == "__main__":
    unittest.main()
