"""Windows 更新事务行为测试：只操作合成临时目录，不启动真实应用。

Windows 上执行生成的原始脚本，文件操作转交系统命令并在指定边界注入失败。
启动操作仅记录，不代表真实应用就绪；非 Windows 跳过不能作为行为验收通过。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

import app_updater


# 包装器只注入故障与限制操作范围；正常文件操作仍由系统命令实际执行。
POWERSHELL_HARNESS = r"""
$ErrorActionPreference = 'Stop'
$global:Fixture = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'fixture.json') -Raw | ConvertFrom-Json
$global:FixtureEvents = Join-Path $PSScriptRoot 'events.jsonl'
$global:FixtureRobocopy = Join-Path $env:SystemRoot 'System32\robocopy.exe'
$global:FixtureNewPrefix = $global:Fixture.target + '.new.'
$global:FixtureExeLock = $null

function Assert-FixturePath([string]$Path) {
  $full = [IO.Path]::GetFullPath($Path)
  $root = [IO.Path]::GetFullPath($global:Fixture.root).TrimEnd('\') + '\'
  if (-not $full.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
    throw "fixture boundary violation: $full"
  }
}
function Write-FixtureEvent($Kind, $Source, $Destination) {
  $line = @{kind=$Kind; source=$Source; destination=$Destination} | ConvertTo-Json -Compress
  [IO.File]::AppendAllText($global:FixtureEvents, $line + [Environment]::NewLine)
}
function Find-StageRoot {
  $dir = @(Get-ChildItem -LiteralPath $global:Fixture.root -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName.StartsWith($global:FixtureNewPrefix, [StringComparison]::OrdinalIgnoreCase) }) |
    Select-Object -First 1
  if ($dir) { return $dir.FullName }
  return $null
}
function Move-Item {
  [CmdletBinding()]
  param([string]$LiteralPath, [string]$Destination, [switch]$Force)
  Assert-FixturePath $LiteralPath
  Assert-FixturePath $Destination
  Write-FixtureEvent 'move' $LiteralPath $Destination
  $srcParentLeaf = Split-Path -Leaf (Split-Path -Parent $LiteralPath)
  $srcLeaf = Split-Path -Leaf $LiteralPath
  $dstParentLeaf = Split-Path -Leaf (Split-Path -Parent $Destination)
  if (($global:Fixture.case -eq 'restore_swap_internal' -and
       $LiteralPath.StartsWith($global:FixtureNewPrefix, [StringComparison]::OrdinalIgnoreCase) -and
       $srcParentLeaf -eq 'restore' -and $srcLeaf -eq '_internal') -or
      ($global:Fixture.case -eq 'restore_swap_and_compensation_failure' -and
       $LiteralPath.StartsWith($global:FixtureNewPrefix, [StringComparison]::OrdinalIgnoreCase) -and
       $srcParentLeaf -eq 'restore' -and $srcLeaf -eq '_internal') -or
      ($global:Fixture.case -eq 'restore_displace_internal' -and
       $LiteralPath -eq $global:Fixture.targetInternal -and
       $Destination.StartsWith($global:FixtureNewPrefix, [StringComparison]::OrdinalIgnoreCase) -and
       $dstParentLeaf -eq 'failed')) {
    Write-FixtureEvent 'injected' $global:Fixture.case ''
    throw 'injected rollback atomic move failure'
  }
  if ($global:Fixture.case -eq 'move_exe' -and $LiteralPath -eq $global:Fixture.targetExe) {
    Write-FixtureEvent 'injected' 'move_exe' ''
    throw 'injected second managed unit move failure'
  }
  if ($global:Fixture.case -eq 'partial_move' -and $LiteralPath -eq $global:Fixture.targetInternal) {
    Microsoft.PowerShell.Management\New-Item -ItemType Directory -Path $Destination | Out-Null
    Microsoft.PowerShell.Management\Move-Item -LiteralPath (Join-Path $LiteralPath 'runtime.dll') -Destination (Join-Path $Destination 'runtime.dll')
    Write-FixtureEvent 'injected' 'partial_move' ''
    throw 'injected directory move failure after one real file move'
  }
  Microsoft.PowerShell.Management\Move-Item @PSBoundParameters
}
function Copy-Item {
  [CmdletBinding()]
  param([string]$LiteralPath, [string]$Destination, [switch]$Force, [switch]$Recurse)
  Assert-FixturePath $LiteralPath
  Assert-FixturePath $Destination
  Write-FixtureEvent 'copy' $LiteralPath $Destination
  if ($global:Fixture.case -eq 'copy_exe' -and $LiteralPath -eq $global:Fixture.stagedExe) {
    [IO.File]::WriteAllBytes($Destination, [byte[]]@(78))
    Write-FixtureEvent 'injected' 'copy_exe' ''
    throw 'injected disk full while staging new exe'
  }
  if ($global:Fixture.case -eq 'stage_restore_internal_failure' -and $LiteralPath -eq $global:Fixture.targetInternal) {
    Microsoft.PowerShell.Management\New-Item -ItemType Directory -Path $Destination | Out-Null
    Microsoft.PowerShell.Management\Copy-Item -LiteralPath (Join-Path $LiteralPath 'runtime.dll') -Destination (Join-Path $Destination 'runtime.dll')
    Write-FixtureEvent 'injected' 'stage_restore_internal_failure' ''
    throw 'injected disk full while pre-staging old _internal'
  }
  if ($global:Fixture.case -eq 'stage_restore_exe_failure' -and $LiteralPath -eq $global:Fixture.targetExe) {
    [IO.File]::WriteAllBytes($Destination, [byte[]]@(78))
    Write-FixtureEvent 'injected' 'stage_restore_exe_failure' ''
    throw 'injected disk full while pre-staging old exe'
  }
  Microsoft.PowerShell.Management\Copy-Item @PSBoundParameters
  if ($global:Fixture.case -eq 'stage_restore_corrupt' -and $LiteralPath -eq $global:Fixture.targetExe) {
    $bytes = [IO.File]::ReadAllBytes($Destination)
    $bytes[0] = $bytes[0] -bxor 1
    [IO.File]::WriteAllBytes($Destination, $bytes)
    Write-FixtureEvent 'injected' 'stage_restore_corrupt' ''
  }
}
function Remove-Item {
  [CmdletBinding()]
  param([string]$LiteralPath, [switch]$Force, [switch]$Recurse)
  Assert-FixturePath $LiteralPath
  if ($global:Fixture.case -eq 'atomic_replace_exe' -and
      $LiteralPath.StartsWith($global:FixtureNewPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    # 清理前读取真实磁盘：旧版已换入，被换出的新版由 File.Replace 留在 failed\CampusKeep.exe。
    $failedExe = Join-Path (Join-Path $LiteralPath 'failed') 'CampusKeep.exe'
    if (-not (Test-Path -LiteralPath $failedExe) -or
        [Convert]::ToBase64String([IO.File]::ReadAllBytes($global:Fixture.targetExe)) -ne
        [Convert]::ToBase64String([IO.File]::ReadAllBytes($global:Fixture.backupExe)) -or
        [Convert]::ToBase64String([IO.File]::ReadAllBytes($failedExe)) -ne
        [Convert]::ToBase64String([IO.File]::ReadAllBytes($global:Fixture.stagedExe))) {
      throw 'atomic replacement did not preserve old target and displaced new file'
    }
    Write-FixtureEvent 'replace_result' $failedExe $global:Fixture.targetExe
  }
  Write-FixtureEvent 'remove' $LiteralPath ''
  Microsoft.PowerShell.Management\Remove-Item @PSBoundParameters
}
function robocopy {
  param([string]$Source, [string]$Destination, [Parameter(ValueFromRemainingArguments=$true)][string[]]$Options)
  Assert-FixturePath $Source
  Assert-FixturePath $Destination
  Write-FixtureEvent 'robocopy' $Source $Destination
  if ($global:Fixture.case -eq 'copy_internal') {
    & $global:FixtureRobocopy $Source $Destination runtime.dll /R:0 /W:0 /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw 'fixture partial robocopy setup failed' }
    Write-FixtureEvent 'injected' 'copy_internal' ''
    $global:LASTEXITCODE = 8
    return
  }
  & $global:FixtureRobocopy $Source $Destination @Options | Out-Null
  $global:LASTEXITCODE = $LASTEXITCODE
}
function Start-Process {
  [CmdletBinding()]
  param([string]$FilePath, [string]$WorkingDirectory, [switch]$PassThru)
  Assert-FixturePath $FilePath
  Assert-FixturePath $WorkingDirectory
  $kind = if ($PassThru) { 'launch_new' } else { 'launch_old' }
  Write-FixtureEvent $kind $FilePath $WorkingDirectory
  if ($PassThru) {
    # 仅提供启动边界的控制组，不把模拟存活描述为真实应用验收。
    $c = $global:Fixture.case
    if ($c -in @(
        'launch_failed', 'missing_unit', 'missing_backup', 'restore_stage_missing',
        'restore_stage_corrupt', 'restore_swap_internal', 'restore_swap_exe',
        'restore_displace_internal', 'atomic_replace_exe', 'restore_swap_and_compensation_failure')) {
      $stageRoot = Find-StageRoot
      if ($c -eq 'missing_unit') {
        Microsoft.PowerShell.Management\Move-Item -LiteralPath $global:Fixture.backupExe -Destination $global:Fixture.rescue
        Write-FixtureEvent 'injected' $c ''
      } elseif ($c -eq 'missing_backup') {
        Microsoft.PowerShell.Management\Move-Item -LiteralPath $global:Fixture.backup -Destination $global:Fixture.rescue
        Write-FixtureEvent 'injected' $c ''
      } elseif ($c -eq 'restore_stage_missing') {
        $restoreExe = Join-Path (Join-Path $stageRoot 'restore') 'CampusKeep.exe'
        Microsoft.PowerShell.Management\Remove-Item -LiteralPath $restoreExe -Force
        Write-FixtureEvent 'injected' $c ''
      } elseif ($c -eq 'restore_stage_corrupt') {
        # 保持长度但破坏预暂存旧版内容，确认回滚前预检逐字节比对而非仅看存在或长度。
        $restoreExe = Join-Path (Join-Path $stageRoot 'restore') 'CampusKeep.exe'
        $bytes = [IO.File]::ReadAllBytes($restoreExe)
        $bytes[0] = $bytes[0] -bxor 1
        [IO.File]::WriteAllBytes($restoreExe, $bytes)
        Write-FixtureEvent 'injected' $c ''
      } elseif ($c -eq 'restore_swap_exe') {
        # 真正锁住目标，令未改写的 .NET File.Replace 触发 Windows 共享冲突。
        $global:FixtureExeLock = [IO.File]::Open($global:Fixture.targetExe,
          [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::None)
        Write-FixtureEvent 'locked' $global:Fixture.targetExe ''
        Write-FixtureEvent 'injected' $c ''
      } elseif ($c -in @('launch_failed', 'atomic_replace_exe')) {
        Write-FixtureEvent 'injected' $c ''
      }
      [pscustomobject]@{HasExited=$true; Id=4242; ExitCode=17}
      return
    }
    [pscustomobject]@{HasExited=$false; Id=4242; ExitCode=$null}
  }
}
function Stop-Process { throw 'fixture forbids process termination' }
function Get-Process { throw 'fixture forbids querying real processes' }
try {
  & (Join-Path $PSScriptRoot 'apply.ps1')
  $code = $LASTEXITCODE
} finally {
  if ($global:FixtureExeLock) {
    $global:FixtureExeLock.Dispose()
    $global:FixtureExeLock = $null
  }
}
exit $code
"""


def file_tree(root):
    """逐字节快照，包含空目录，避免只核对路径存在。"""
    return {
        path.relative_to(root).as_posix(): None if path.is_dir() else path.read_bytes()
        for path in sorted(root.rglob("*"))
    }


def write_tree(root, files):
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


class WindowsStageValidationTests(unittest.TestCase):
    def test_selects_synthetic_nested_bundle_without_changing_files(self):
        with tempfile.TemporaryDirectory(prefix="ck-stage-") as td:
            root = Path(td)
            app = root / "portable"
            write_tree(app, {"CampusKeep.exe": b"synthetic", "_internal/runtime.dll": b"runtime"})
            before = file_tree(root)
            self.assertEqual(app_updater.validate_staged_windows_dir(root), app)
            self.assertEqual(file_tree(root), before)

    def test_rejects_incomplete_bundle_without_changing_files(self):
        with tempfile.TemporaryDirectory(prefix="ck-stage-") as td:
            root = Path(td)
            for files, reason in (({}, "update_missing_windows_exe"), ({"CampusKeep.exe": b"old"}, "update_incomplete_windows_bundle")):
                with self.subTest(reason=reason):
                    write_tree(root, files)
                    before = file_tree(root)
                    with self.assertRaisesRegex(RuntimeError, reason):
                        app_updater.validate_staged_windows_dir(root)
                    self.assertEqual(file_tree(root), before)

    def test_generated_script_contains_preflight_and_marker_contracts(self):
        script = app_updater.build_windows_apply_script(
            Path(r"C:\CampusKeep"), Path(r"C:\stage\portable"), "CampusKeep.exe", 0, Path(r"C:\stage")
        )
        self.assertIn("function Write-RollbackIncomplete($reason, $detail)", script)
        self.assertIn("Write-RollbackIncomplete 'previous backup exists'", script)
        self.assertIn("Assert-RestoreCopy $backupUnit $stagedUnit", script)
        self.assertIn("rollback staging failed; targets untouched", script)
        self.assertIn("[System.IO.File]::Replace($stagedUnit, $targetUnit, $failedUnit, $true)", script)
        self.assertLess(
            script.index("function Write-RollbackIncomplete($reason, $detail)"),
            script.index("if (Test-Path -LiteralPath $backup)"),
        )
        self.assertLess(
            script.index("Assert-RestoreCopy $backupUnit $stagedUnit"),
            script.index("[System.IO.File]::Replace($stagedUnit, $targetUnit, $failedUnit, $true)"),
        )


@unittest.skipUnless(sys.platform == "win32", "需要真实 Windows PowerShell 和 robocopy；当前平台跳过，Windows 事务行为待验证")
class WindowsUpdateTransactionTests(unittest.TestCase):
    OLD = {"CampusKeep.exe": b"OLD synthetic exe\x00", "_internal/runtime.dll": b"OLD runtime\x00", "_internal/nested/legacy.dll": b"OLD nested"}
    NEW = {"CampusKeep.exe": b"NEW synthetic exe\x00", "_internal/runtime.dll": b"NEW runtime\x00", "_internal/nested/current.dll": b"NEW nested"}
    USER = {"campuskeep-base-dir.txt": b"D:\\synthetic-user-library\r\n", "data/notes.db": b"synthetic private notes\x00", "settings.json": b'{"user":"synthetic"}', "unmanaged.exe": b"unmanaged"}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ck-transaction-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        # 路径同时覆盖空格、汉字、单引号、美元和百分号，确保无变量展开。
        self.target = self.root / "旧版 ' $ % 校园"
        self.cleanup = self.root / "staging"
        self.staged = self.cleanup / "portable"
        self.backup = Path("{}.backup.{}".format(self.target, os.getpid()))
        self.rescue = self.root / "rescued-backup"
        self.script = self.root / "apply.ps1"
        self.runner = self.root / "runner.ps1"
        self.log = self.root / "apply_update_{}.log".format(os.getpid())
        write_tree(self.target, dict(self.OLD, **self.USER))
        write_tree(self.staged, self.NEW)
        (self.target / "data/empty").mkdir()
        (self.target / "_internal/empty").mkdir()
        self.generated_markers = set()
        self.user_before = self.user_tree()
        self.staged_before = file_tree(self.staged)
        self.old_tree = file_tree(self.target)
        system_root = Path(os.environ["SystemRoot"])
        self.powershell = system_root / "System32/WindowsPowerShell/v1.0/powershell.exe"
        # Windows 缺少必需工具时直接失败，不悄悄转成通过或模拟执行。
        self.assertTrue(self.powershell.is_file(), "缺少 Windows PowerShell 5.1")
        self.assertTrue((system_root / "System32/robocopy.exe").is_file(), "缺少系统 robocopy")

    def user_tree(self):
        return {name: content for name, content in self.target_tree().items() if name not in ("CampusKeep.exe", "_internal") and not name.startswith("_internal/")}

    def target_tree(self):
        # 恢复凭据单独严格验收，原有用户文件仍全部逐字节比较。
        return {name: content for name, content in file_tree(self.target).items() if name not in self.generated_markers}

    def run_case(self, case):
        markers_before = {path.name for path in self.target.glob("rollback-recovery-needed*.txt")}
        fixture = {
            "case": case, "root": str(self.root), "target": str(self.target),
            "targetExe": str(self.target / "CampusKeep.exe"),
            "targetInternal": str(self.target / "_internal"), "stagedExe": str(self.staged / "CampusKeep.exe"),
            "stagedInternal": str(self.staged / "_internal"),
            "backup": str(self.backup), "backupExe": str(self.backup / "CampusKeep.exe"),
            "backupInternal": str(self.backup / "_internal"), "rescue": str(self.rescue),
        }
        (self.root / "fixture.json").write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8-sig")
        # 不改写生成脚本的任何事务语句；故障仅由外围命令包装器注入。
        self.script.write_text(app_updater.build_windows_apply_script(self.target, self.staged, "CampusKeep.exe", 0, self.cleanup), encoding="utf-8-sig")
        self.runner.write_text(POWERSHELL_HARNESS, encoding="utf-8-sig")
        result = subprocess.run(
            [str(self.powershell), "-NoProfile", "-NonInteractive", "-InputFormat", "None", "-ExecutionPolicy", "Bypass", "-File", str(self.runner)],
            cwd=str(self.root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45,
        )
        events_file = self.root / "events.jsonl"
        self.events = [json.loads(line) for line in events_file.read_text(encoding="utf-8-sig").splitlines()] if events_file.exists() else []
        self.log_text = self.log.read_text(encoding="utf-8-sig") if self.log.exists() else ""
        self.diagnostic = "exit={}\nstdout={!r}\nstderr={!r}\nlog={}\nevents={!r}".format(result.returncode, result.stdout, result.stderr, self.log_text, self.events)
        new_markers = {path.name for path in self.target.glob("rollback-recovery-needed*.txt")} - markers_before
        if result.returncode == 2:
            self.assertEqual(len(new_markers), 1, self.diagnostic)
            marker = self.target / next(iter(new_markers))
            self.assertTrue(marker.is_file(), self.diagnostic)
            marker_text = marker.read_text(encoding="utf-8-sig")
            self.assertIn("rollback_incomplete", marker_text, self.diagnostic)
            self.assertIn(str(self.backup), marker_text, self.diagnostic)
            self.assertIn("Do not launch", marker_text, self.diagnostic)
            self.assertIn("rollback_incomplete", self.log_text, self.diagnostic)
            self.assertIn("launch suppressed", self.log_text, self.diagnostic)
            self.assertFalse(any(event["kind"] == "launch_old" for event in self.events), self.diagnostic)
        else:
            self.assertEqual(new_markers, set(), self.diagnostic)
        self.generated_markers = new_markers
        self.assertEqual(self.user_tree(), self.user_before, self.diagnostic)
        if case != "success":
            self.assertNotEqual(result.returncode, 0, self.diagnostic)
            self.assertNotIn("update succeeded", self.log_text, self.diagnostic)
            self.assertEqual(file_tree(self.staged), self.staged_before, self.diagnostic)
            self.assertTrue(self.script.is_file(), self.diagnostic)
            self.assertTrue(self.log.is_file(), self.diagnostic)
        if case not in ("success", "existing_backup"):
            self.assertTrue(any(event["kind"] == "injected" and event["source"] == case for event in self.events), self.diagnostic)
        return result.returncode

    def assert_restored(self):
        self.assertEqual(self.target_tree(), self.old_tree, self.diagnostic)
        self.assertFalse(list(self.root.glob(self.target.name + ".new.*")), self.diagnostic)

    def assert_backup_intact(self):
        expected = {name: content for name, content in self.old_tree.items() if name in ("CampusKeep.exe", "_internal") or name.startswith("_internal/")}
        self.assertEqual(file_tree(self.backup), expected, self.diagnostic)

    def assert_prestage_abort_untouched(self, case):
        self.assertEqual(self.run_case(case), 1, self.diagnostic)
        self.assert_restored()
        self.assertFalse(self.backup.exists(), self.diagnostic)
        self.assertIn("staging failed; targets untouched", self.log_text, self.diagnostic)
        self.assertFalse(any(event["kind"] in ("move", "launch_new") for event in self.events), self.diagnostic)
        self.assertEqual(sum(event["kind"] == "launch_old" for event in self.events), 1, self.diagnostic)

    # ---- 预暂存阶段失败（目标目录与备份均零触碰） ----
    def test_partial_robocopy_failure_aborts_before_touching_targets(self):
        self.assert_prestage_abort_untouched("copy_internal")

    def test_exe_stage_copy_failure_aborts_before_touching_targets(self):
        self.assert_prestage_abort_untouched("copy_exe")

    def test_prestage_old_internal_copy_failure_aborts_before_touching_targets(self):
        self.assert_prestage_abort_untouched("stage_restore_internal_failure")

    def test_prestage_old_exe_copy_failure_aborts_before_touching_targets(self):
        self.assert_prestage_abort_untouched("stage_restore_exe_failure")

    def test_prestage_restore_copy_corruption_aborts_before_touching_targets(self):
        self.assert_prestage_abort_untouched("stage_restore_corrupt")

    # ---- 切入与回滚阶段事务不变量 ----
    def test_second_move_failure_restores_only_completed_backup(self):
        self.assertEqual(self.run_case("move_exe"), 1, self.diagnostic)
        self.assert_restored()
        self.assertEqual((self.backup / "_internal/runtime.dll").read_bytes(), self.OLD["_internal/runtime.dll"])
        self.assertFalse((self.backup / "CampusKeep.exe").exists())
        target_exe = str(self.target / "CampusKeep.exe")
        self.assertFalse(any(event["kind"] == "remove" and event["source"] == target_exe for event in self.events), self.diagnostic)
        self.assertEqual(sum(event["kind"] == "launch_old" for event in self.events), 1, self.diagnostic)

    def test_partial_directory_move_preserves_unclaimed_target_and_recovery_material(self):
        self.assertEqual(self.run_case("partial_move"), 2, self.diagnostic)
        self.assertEqual((self.target / "CampusKeep.exe").read_bytes(), self.OLD["CampusKeep.exe"])
        self.assertEqual((self.target / "_internal/nested/legacy.dll").read_bytes(), self.OLD["_internal/nested/legacy.dll"])
        self.assertEqual((self.backup / "_internal/runtime.dll").read_bytes(), self.OLD["_internal/runtime.dll"])
        self.assertFalse(any(event["kind"] in ("remove", "launch_new", "launch_old") for event in self.events), self.diagnostic)
        self.assertTrue(list(self.root.glob(self.target.name + ".new.*")), self.diagnostic)

    def test_existing_user_recovery_marker_is_preserved_and_diagnostic_uses_unique_name(self):
        marker = self.target / "rollback-recovery-needed.txt"
        original = b"User-owned recovery notes\r\n\x00\xff\xfe\x80"
        marker.write_bytes(original)
        self.user_before = self.user_tree()
        self.old_tree = self.target_tree()
        self.assertEqual(self.run_case("restore_stage_corrupt"), 2, self.diagnostic)
        self.assertEqual(marker.read_bytes(), original, self.diagnostic)
        self.assertIn(marker.name, self.target_tree(), self.diagnostic)
        generated_name = next(iter(self.generated_markers))
        self.assertRegex(generated_name, r"^rollback-recovery-needed\.[0-9]+\.[0-9a-f]{32}\.txt$")
        diagnostic = (self.target / generated_name).read_text(encoding="utf-8")
        self.assertIn("回滚未完成，请勿启动 CampusKeep。", diagnostic, self.diagnostic)
        self.assertIn("rollback staging failed; targets untouched", diagnostic, self.diagnostic)
        self.assert_backup_intact()

    def test_missing_unit_preflight_preserves_new_target_and_remaining_backup(self):
        self.assertEqual(self.run_case("missing_unit"), 2, self.diagnostic)
        self.assertEqual((self.rescue).read_bytes(), self.OLD["CampusKeep.exe"])
        self.assertEqual((self.target / "CampusKeep.exe").read_bytes(), self.NEW["CampusKeep.exe"])
        self.assertEqual(file_tree(self.target / "_internal"), file_tree(self.staged / "_internal"))
        self.assertEqual((self.backup / "_internal/runtime.dll").read_bytes(), self.OLD["_internal/runtime.dll"])
        self.assertIn("rollback backup missing", self.log_text)
        self.assertFalse(any(event["kind"] in ("remove", "launch_old") for event in self.events), self.diagnostic)

    def test_missing_backup_directory_preserves_target_staging_and_rescued_old_files(self):
        self.assertEqual(self.run_case("missing_backup"), 2, self.diagnostic)
        for name, content in self.OLD.items():
            self.assertEqual((self.rescue / name).read_bytes(), content)
            self.assertEqual((self.target / name).read_bytes() if (self.target / name).exists() else None, self.NEW.get(name))
        self.assertFalse(any(event["kind"] in ("remove", "launch_old") for event in self.events), self.diagnostic)

    def assert_rollback_preflight_failure_preserves_targets(self, case):
        self.assertEqual(self.run_case(case), 2, self.diagnostic)
        self.assert_backup_intact()
        expected = dict(self.user_before, **self.staged_before)
        self.assertEqual(self.target_tree(), expected, self.diagnostic)
        self.assertFalse(any(event["kind"] in ("remove", "launch_old") for event in self.events), self.diagnostic)
        launch_idx = next(i for i, event in enumerate(self.events) if event["kind"] == "launch_new")
        self.assertFalse(any(event["kind"] == "move" for event in self.events[launch_idx:]), self.diagnostic)
        self.assertIn("rollback error verifying unit", self.log_text)
        self.assertIn("targets untouched", self.log_text)
        self.assertTrue(list(self.root.glob(self.target.name + ".new.*")), self.diagnostic)

    def test_missing_restore_stage_unit_is_detected_before_any_target_move(self):
        self.assert_rollback_preflight_failure_preserves_targets("restore_stage_missing")

    def test_silent_restore_stage_corruption_is_detected_before_any_target_move(self):
        self.assert_rollback_preflight_failure_preserves_targets("restore_stage_corrupt")

    def test_first_restore_swap_failure_continues_other_unit_without_deleting_recovery_material(self):
        self.assertEqual(self.run_case("restore_swap_internal"), 2, self.diagnostic)
        self.assert_backup_intact()
        self.assertFalse((self.target / "_internal").exists(), self.diagnostic)
        stage_root = next(self.root.glob(self.target.name + ".new.*"))
        self.assertEqual(file_tree(stage_root / "failed/_internal"), file_tree(self.staged / "_internal"), self.diagnostic)
        self.assertEqual((self.target / "CampusKeep.exe").read_bytes(), self.OLD["CampusKeep.exe"], self.diagnostic)
        self.assertEqual(file_tree(stage_root / "restore/_internal"), file_tree(self.backup / "_internal"), self.diagnostic)
        self.assertFalse(any(event["kind"] in ("remove", "launch_old") for event in self.events), self.diagnostic)
        self.assertIn("rollback error replacing unit _internal", self.log_text)
        self.assertIn("rollback restored unit CampusKeep.exe", self.log_text)

    def test_existing_exe_uses_real_file_replace_without_two_move_gap(self):
        self.assertIn(
            "[System.IO.File]::Replace($stagedUnit, $targetUnit, $failedUnit, $true)",
            app_updater.build_windows_apply_script(self.target, self.staged, "CampusKeep.exe", 0, self.cleanup),
        )
        self.assertEqual(self.run_case("atomic_replace_exe"), 1, self.diagnostic)
        self.assert_restored()
        self.assert_backup_intact()
        self.assertEqual(sum(event["kind"] == "replace_result" for event in self.events), 1, self.diagnostic)
        launch_idx = next(i for i, event in enumerate(self.events) if event["kind"] == "launch_new")
        self.assertFalse(any(
            event["kind"] == "move" and
            (Path(event["source"]).name == "CampusKeep.exe" or Path(event["destination"]).name == "CampusKeep.exe")
            for event in self.events[launch_idx:]
        ), self.diagnostic)
        self.assertEqual(sum(event["kind"] == "launch_old" for event in self.events), 1, self.diagnostic)

    def test_swap_and_compensation_failure_keeps_complete_backup_marks_recovery_and_never_launches(self):
        self.assertEqual(self.run_case("restore_swap_and_compensation_failure"), 2, self.diagnostic)
        self.assert_backup_intact()
        self.assertFalse((self.target / "_internal").exists(), self.diagnostic)
        self.assertEqual((self.target / "CampusKeep.exe").read_bytes(), self.OLD["CampusKeep.exe"], self.diagnostic)
        stage_root = next(self.root.glob(self.target.name + ".new.*"))
        self.assertEqual(file_tree(stage_root / "restore/_internal"), file_tree(self.backup / "_internal"), self.diagnostic)
        self.assertEqual(file_tree(stage_root / "failed/_internal"), file_tree(self.staged / "_internal"), self.diagnostic)
        attempts = [event for event in self.events if event["kind"] == "move" and event["source"] == str(stage_root / "restore/_internal")]
        self.assertEqual(len(attempts), 2, self.diagnostic)
        self.assertFalse(any(event["kind"] == "move" and event["source"].startswith(str(stage_root / "failed")) for event in self.events), self.diagnostic)
        self.assertFalse(any(event["kind"] in ("remove", "launch_old") for event in self.events), self.diagnostic)
        self.assertIn("rollback error compensating unit _internal", self.log_text, self.diagnostic)
        self.assertNotIn("rollback restored managed units", self.log_text, self.diagnostic)

    def test_displacement_failure_continues_other_unit_and_preserves_existing_target(self):
        self.assertEqual(self.run_case("restore_displace_internal"), 2, self.diagnostic)
        self.assert_backup_intact()
        self.assertEqual(file_tree(self.target / "_internal"), file_tree(self.staged / "_internal"), self.diagnostic)
        self.assertEqual((self.target / "CampusKeep.exe").read_bytes(), self.OLD["CampusKeep.exe"], self.diagnostic)
        self.assertFalse(any(event["kind"] in ("remove", "launch_old") for event in self.events), self.diagnostic)
        self.assertIn("rollback restored unit CampusKeep.exe", self.log_text)

    def test_later_swap_failure_keeps_backups_and_displaced_earlier_unit(self):
        self.assertEqual(self.run_case("restore_swap_exe"), 2, self.diagnostic)
        self.assert_backup_intact()
        self.assertTrue(any(event["kind"] == "locked" and event["source"] == str(self.target / "CampusKeep.exe") for event in self.events), self.diagnostic)
        self.assertEqual(file_tree(self.target / "_internal"), file_tree(self.backup / "_internal"), self.diagnostic)
        self.assertEqual((self.target / "CampusKeep.exe").read_bytes(), self.NEW["CampusKeep.exe"], self.diagnostic)
        stage_root = next(self.root.glob(self.target.name + ".new.*"))
        self.assertEqual(file_tree(stage_root / "failed/_internal"), file_tree(self.staged / "_internal"), self.diagnostic)
        self.assertEqual((stage_root / "restore/CampusKeep.exe").read_bytes(), self.OLD["CampusKeep.exe"], self.diagnostic)
        self.assertFalse(any(event["kind"] in ("remove", "launch_old") for event in self.events), self.diagnostic)

    def test_new_process_exit_after_copy_rolls_back_managed_units_and_keeps_user_data(self):
        """新版文件已就位但启动即退出时，完整恢复受管单元与同级用户状态。"""
        self.assertEqual(self.run_case("launch_failed"), 1, self.diagnostic)
        self.assert_restored()
        self.assert_backup_intact()
        self.assertEqual(
            (self.target / "campuskeep-base-dir.txt").read_bytes(),
            self.USER["campuskeep-base-dir.txt"],
            self.diagnostic,
        )
        self.assertEqual(
            (self.target / "data/notes.db").read_bytes(),
            self.USER["data/notes.db"],
            self.diagnostic,
        )
        self.assertEqual(sum(event["kind"] == "launch_new" for event in self.events), 1, self.diagnostic)
        self.assertEqual(sum(event["kind"] == "launch_old" for event in self.events), 1, self.diagnostic)
        self.assertIn("new exe exited prematurely (code=17); rolling back", self.log_text)

    def test_existing_backup_is_not_claimed_or_deleted(self):
        write_tree(self.backup, {"CampusKeep.exe": b"prior recoverable exe", "_internal/runtime.dll": b"prior recoverable runtime"})
        before = file_tree(self.backup)
        self.assertEqual(self.run_case("existing_backup"), 2, self.diagnostic)
        self.assert_restored()
        self.assertEqual(file_tree(self.backup), before)
        self.assertEqual(self.events, [], self.diagnostic)
        self.assertIn("previous backup exists", self.log_text)

    def test_success_control_replaces_only_managed_units_with_mocked_launch(self):
        self.assertEqual(self.run_case("success"), 0, self.diagnostic)
        for name, content in self.NEW.items():
            self.assertEqual((self.target / name).read_bytes(), content)
        self.assertFalse((self.target / "_internal/nested/legacy.dll").exists())
        self.assertFalse(self.backup.exists())
        self.assertFalse(list(self.root.glob(self.target.name + ".new.*")), self.diagnostic)
        self.assertFalse(self.cleanup.exists())
        self.assertFalse(self.script.exists())
        self.assertEqual(sum(event["kind"] == "launch_new" for event in self.events), 1)
        self.assertEqual(sum(event["kind"] == "launch_old" for event in self.events), 0)
        self.assertIn("application readiness not verified", self.log_text)


if __name__ == "__main__":
    unittest.main()
