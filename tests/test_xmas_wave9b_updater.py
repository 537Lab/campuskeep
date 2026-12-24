"""限流回退校验和同卷更新事务回归测试。"""
from contextlib import nullcontext
import hashlib
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError

import app_updater


class UpdaterTests(unittest.TestCase):
    def test_rate_limit_checks_extensionless_manifest_before_unpacking(self):
        asset = "CampusKeep-Windows-x64.zip"
        digest = hashlib.sha256(b"official").hexdigest()
        release = f"https://github.com/{app_updater.GITHUB_REPO}/releases"
        requests = []

        def fetch(request, timeout):
            url = request.full_url
            requests.append(url)
            if url == app_updater.LATEST_RELEASE_API:
                raise HTTPError(url, 429, "rate limit", {}, None)
            if url == f"{release}/latest":
                response = BytesIO()
                response.geturl = lambda: f"{release}/tag/v9.0.0"
                return response
            if url.endswith("/SHA256SUMS.txt"):
                raise HTTPError(url, 404, "missing", {}, None)
            if url.endswith("/SHA256SUMS"):
                return BytesIO(f"{digest}  {listed_asset}\n".encode())
            self.assertTrue(url.endswith("/" + asset))
            response = BytesIO(b"tampered")
            response.headers = {}
            return response

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(app_updater, "expected_asset_name", return_value=asset), \
                mock.patch("platform_compat.safe_proxy_handler"), \
                mock.patch("urllib.request.build_opener") as opener, \
                mock.patch.object(threading.Thread, "start", threading.Thread.run), \
                mock.patch.object(app_updater, "_safe_extract_zip") as unpack:
            opener.return_value.open.side_effect = fetch
            updater = app_updater.AppUpdater(mock.MagicMock(root=Path(td) / "data"), nullcontext, None)
            listed_asset = asset
            info = updater._fetch_latest_release()
            self.assertEqual(requests[-2:], [
                f"{release}/download/v9.0.0/SHA256SUMS.txt",
                f"{release}/download/v9.0.0/SHA256SUMS",
            ])
            self.assertEqual(info["sha256"], digest)
            updater._update(**info, available=True, install_target={"supported": True})
            state = updater.download_and_stage(auto_apply=False)
            self.assertEqual((state["status"], state["message"]), ("failed", "update_checksum_mismatch"))
            unpack.assert_not_called()
            listed_asset = "other.zip"
            with self.assertRaisesRegex(RuntimeError, "update_checksum_missing"):
                updater._fetch_latest_release()

    def test_windows_stages_and_verifies_before_switch_and_rollback_never_copies(self):
        script = app_updater.build_windows_apply_script(
            r"D:\CampusKeep", r"C:\update\stage", "CampusKeep.exe", 0, r"C:\update")
        steps = [
            '$newStage = "$target.new.',
            "$newInternal = Join-Path $newStage '_internal'",
            "$newExe = Join-Path $newStage $exeName",
            "robocopy $stagedInternal $newInternal",
            "if ($LASTEXITCODE -ge 8) { throw",
            "Copy-Item -LiteralPath $stagedExe -Destination $newExe",
            "Assert-RestoreCopy $stagedInternal $newInternal",
            "Assert-RestoreCopy $stagedExe $newExe",
            "Assert-RestoreCopy $savedUnit $restoreUnit",
            "staging failed; targets untouched",
            "Move-Item -LiteralPath $targetInternal -Destination $backupInternal",
            "Move-Item -LiteralPath $targetExe -Destination $backupExe",
            "[System.IO.Directory]::Move($newInternal, $targetInternal)",
            "[System.IO.File]::Move($newExe, $targetExe)",
            "$started = Start-Process",
        ]
        offsets = [script.index(step) for step in steps]
        self.assertEqual(offsets, sorted(offsets))
        rollback = script[script.index("function Invoke-Rollback"):]
        self.assertNotIn("Copy-Item", rollback)
        self.assertNotIn("robocopy", rollback)
        self.assertIn("$stagedUnit = Join-Path $restoreStage $unit", rollback)
        self.assertIn("Move-Item -LiteralPath $stagedUnit -Destination $targetUnit", rollback)

    @unittest.skipUnless(sys.platform == "darwin", "需要 macOS renamex_np")
    def test_macos_interruption_after_swap_keeps_both_bundles(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "CampusKeep.app"
            staged = root / "stage" / "CampusKeep.app"
            target.mkdir()
            staged.mkdir(parents=True)
            (target / "version").write_text("old")
            (staged / "version").write_text("new")
            old_inode = target.stat().st_ino
            script = app_updater.build_macos_apply_script(target, staged, 0, 0, staged.parent)
            self.assertIn("renamex_np", script)
            self.assertNotIn('mv "$TARGET"', script)
            self.assertNotIn('rm -rf "$TARGET"', script)
            # 在交换后的首次启动处终止助手，不能依赖后续清理或恢复步骤。
            script = script.replace('/usr/bin/open -n "$TARGET"', "exit 73")
            result = subprocess.run(["/bin/sh"], input=script, text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 73, result.stderr)
            backup = Path(f"{target}.backup.{os.getpid()}")
            self.assertEqual((target / "version").read_text(), "new")
            self.assertEqual(backup.stat().st_ino, old_inode)
            self.assertEqual((backup / "version").read_text(), "old")
