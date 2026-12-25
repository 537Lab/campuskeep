"""CampusKeep 跨平台应用内安全自更新引擎（支持 macOS .app 与 Windows 便携包）。

核心安全与克制原则：
1. 支持三种用户可选策略：
   - 'auto_check'（默认推荐）：打开时自动检测并提示，用户点击后才下载更新；
   - 'auto_install'：检测到新版本后后台自动下载校验，就绪后提示一键重启替换；
   - 'manual'：纯手动，仅用户点击「检查更新」时联网，绝不后台检测。
2. 仅信任固定官方 GitHub 仓库（537Lab/campuskeep）的 HTTPS Release 资产，
   强制进行 SHA-256 校验（如 Release 提供 SHA256SUMS.txt 或 SHA256SUMS）、完整资源结构核验与 macOS codesign 验签。
3. 原子备份替换 + 失败自动回滚：替换失败时立即恢复旧版，且绝不触碰用户独立数据目录与系统钥匙串。
"""
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import settings

GITHUB_REPO = "537Lab/campuskeep"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
CHECKSUM_NAMES = ("SHA256SUMS.txt", "SHA256SUMS")
ALLOWED_DOWNLOAD_PREFIXES = (
    f"https://github.com/{GITHUB_REPO}/releases/download/",
    "https://objects.githubusercontent.com/",
    "https://release-assets.githubusercontent.com/",
)
UPDATE_POLICIES = ("auto_check", "auto_install", "manual")
DEFAULT_UPDATE_POLICY = "auto_check"


def parse_semver(value):
    """返回 SemVer 优先级键，保留预发布顺序，忽略构建元数据。"""
    text = str(value or "").strip()
    match = re.fullmatch(
        r"[vV]?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
        r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
        r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", text)
    if not match:
        raise ValueError("update_invalid_version")
    prerelease = match.group(4)
    identifiers = []
    for part in prerelease.split(".") if prerelease else ():
        if part.isdigit():
            if len(part) > 1 and part.startswith("0"):
                raise ValueError("update_invalid_version")
            identifiers.append((0, int(part)))
        else:
            identifiers.append((1, part))
    return tuple(int(part) for part in match.groups()[:3]) + (
        0 if prerelease else 1, tuple(identifiers))


def is_newer_version(latest, current):
    return parse_semver(latest) > parse_semver(current)


def expected_asset_name():
    if sys.platform == "darwin":
        return "CampusKeep-macOS-arm64.zip"
    if sys.platform == "win32":
        return "CampusKeep-Windows-x64.zip"
    return None


def detect_install_target():
    """定位当前正在运行的正式安装目录，并检查是否支持原地无感替换。"""
    exe = Path(sys.executable).resolve()
    if sys.platform == "darwin":
        for parent in (exe, *exe.parents):
            if parent.suffix == ".app" and (parent / "Contents" / "MacOS" / "CampusKeep").is_file():
                writable = os.access(parent.parent, os.W_OK) and os.access(parent, os.W_OK)
                return {
                    "supported": writable,
                    "kind": "macos_app",
                    "path": str(parent),
                    "reason": None if writable else "install_dir_read_only",
                }
        return {"supported": False, "kind": "source", "path": None, "reason": "running_from_source"}

    if sys.platform == "win32":
        if getattr(sys, "frozen", False):
            app_dir = exe.parent
            writable = os.access(app_dir, os.W_OK)
            return {
                "supported": writable,
                "kind": "windows_dir",
                "path": str(app_dir),
                "exe_path": str(exe),
                "reason": None if writable else "install_dir_read_only",
            }
        return {"supported": False, "kind": "source", "path": None, "reason": "running_from_source"}

    return {"supported": False, "kind": "unsupported", "path": None, "reason": "unsupported_platform"}


def parse_sha256sums(text):
    """解析标准 sha256sum 文本，返回 {文件名: 小写64位hex}。"""
    mapping = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if match:
            digest = match.group(1).lower()
            name = Path(match.group(2).strip()).name
            mapping[name] = digest
    return mapping


def _validate_download_url(url):
    text = str(url or "").strip()
    if not text.startswith("https://"):
        raise ValueError("update_untrusted_url")
    if not any(text.startswith(prefix) for prefix in ALLOWED_DOWNLOAD_PREFIXES):
        raise ValueError("update_untrusted_url")
    return text


def _safe_extract_zip(zip_path, dest_dir):
    """安全解压 ZIP：先解压普通目录与文件，最后创建并二次校验符号链接，严格防御 Zip Slip 与前向符号链接逃逸。"""
    import stat as _stat
    dest = Path(dest_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        entries = [i for i in zf.infolist() if i.filename and not i.filename.startswith("__MACOSX/")]
        for info in entries:
            member_path = (dest / info.filename).resolve()
            if not member_path.is_relative_to(dest):
                raise ValueError("update_unsafe_archive_path")
        symlinks = []
        # 阶段 1：先创建所有普通目录与普通文件（确保解压阶段绝不穿越任何刚创建的符号链接）
        for info in entries:
            unix_mode = (info.external_attr >> 16) & 0o177777
            if _stat.S_ISLNK(unix_mode):
                symlinks.append(info)
                continue
            target = dest / info.filename
            if info.is_dir() or _stat.S_ISDIR(unix_mode):
                target.mkdir(parents=True, exist_ok=True)
                if sys.platform != "win32":
                    os.chmod(target, 0o755)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.parent.resolve().is_relative_to(dest):
                    raise ValueError("update_unsafe_archive_path")
                with zf.open(info, "r") as src_fh, open(target, "wb") as dst_fh:
                    shutil.copyfileobj(src_fh, dst_fh)
                if sys.platform != "win32":
                    perm = unix_mode & 0o777
                    if perm:
                        os.chmod(target, 0o755 if (perm & 0o111) else 0o644)
        # 阶段 2：统一创建符号链接，并在全部创建完毕后二次解析全图防止链式逃逸
        created_links = []
        for info in symlinks:
            target = dest / info.filename
            link_target = zf.read(info).decode("utf-8")
            if os.path.isabs(link_target):
                raise ValueError("update_unsafe_symlink_target")
            if not target.parent.resolve().is_relative_to(dest):
                raise ValueError("update_unsafe_symlink_target")
            resolved_link = (target.parent / link_target).resolve()
            if not resolved_link.is_relative_to(dest):
                raise ValueError("update_unsafe_symlink_target")
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                target.unlink()
            os.symlink(link_target, target)
            created_links.append(target)
        for link_path in created_links:
            if not link_path.resolve().is_relative_to(dest):
                raise ValueError("update_unsafe_symlink_target")
    return dest


def validate_staged_macos_app(stage_dir, expected_version, run_codesign=None):
    """严格校验解压后的 macOS .app 完整性、版本号与代码签名，拦截空壳包。"""
    candidates = [Path(stage_dir) / "CampusKeep.app"]
    if not candidates[0].is_dir():
        candidates = sorted(Path(stage_dir).rglob("CampusKeep.app"))
    if not candidates or not candidates[0].is_dir():
        raise RuntimeError("update_missing_app_bundle")
    app = candidates[0]
    required = [
        app / "Contents" / "MacOS" / "CampusKeep",
        app / "Contents" / "Info.plist",
        app / "Contents" / "Resources" / "ServiceManifest.json",
        app / "Contents" / "Resources" / "BuildInfo.json",
        app / "Contents" / "Resources" / "PythonRuntime.json",
        app / "Contents" / "Resources" / "python" / "bin" / "python3.13",
        app / "Contents" / "Resources" / "service" / "workbench_server.py",
    ]
    for req in required:
        if not req.is_file():
            raise RuntimeError(f"update_incomplete_bundle:{req.name}")
    build_info = json.loads((app / "Contents" / "Resources" / "BuildInfo.json").read_text(encoding="utf-8"))
    staged_ver = str(build_info.get("version") or "").strip()
    if expected_version and parse_semver(staged_ver) != parse_semver(expected_version):
        raise RuntimeError("update_version_mismatch")
    if run_codesign is not None:
        for exe in (app / "Contents" / "MacOS" / "CampusKeep", app / "Contents" / "Resources" / "python" / "bin" / "python3.13"):
            if not os.access(exe, os.X_OK):
                raise RuntimeError(f"update_not_executable:{exe.name}")
        run_codesign(app)
    return app


def validate_staged_windows_dir(stage_dir):
    """校验解压后的 Windows 便携包包含主程序可执行文件与 PyInstaller 运行库目录。"""
    root = Path(stage_dir)
    app_dir = None
    if (root / "CampusKeep.exe").is_file():
        app_dir = root
    else:
        for exe in sorted(root.rglob("CampusKeep.exe")):
            app_dir = exe.parent
            break
    if app_dir is None:
        raise RuntimeError("update_missing_windows_exe")
    if not (app_dir / "_internal").is_dir():
        raise RuntimeError("update_incomplete_windows_bundle")
    return app_dir


def build_macos_apply_script(target_app, staged_app, host_pid, service_pid, cleanup_dir,
                             readiness_ports=None, expected_root_identity=None,
                             readiness_timeout=30, target_version=None):
    """生成原子切换脚本；生产调用会在有界服务就绪验收后才清理旧包。"""
    t = shlex.quote(str(target_app))
    s = shlex.quote(str(staged_app))
    c = shlex.quote(str(cleanup_dir))
    backup_path = Path(f"{target_app}.backup.{os.getpid()}")
    python = Path(sys.executable)
    # 交换后仍从旧包运行回滚，避免依赖启动失败的新版运行时。
    rollback_python = (backup_path / python.relative_to(target_app)
                       if python.is_relative_to(target_app) else python)
    log_path = shlex.quote(str(Path(cleanup_dir).parent / f"apply_update_{os.getpid()}.log"))
    ports = []
    for port in readiness_ports or ():
        try:
            value = int(port)
            if 1 <= value <= 65535 and value not in ports:
                ports.append(value)
        except (TypeError, ValueError):
            continue
    readiness_enabled = bool(ports and re.fullmatch(r"[0-9a-f]{64}", str(expected_root_identity or "")))
    ready_ports = shlex.quote(" ".join(str(port) for port in ports))
    ready_root = shlex.quote(str(expected_root_identity or ""))
    if target_version is None:
        try:
            with (Path(staged_app) / "Contents" / "Info.plist").open("rb") as info:
                target_version = plistlib.load(info).get("CFBundleShortVersionString")
        except (OSError, ValueError, plistlib.InvalidFileException):
            pass
    # Quote the complete ERE so version punctuation cannot become regex/shell syntax.
    ready_version = shlex.quote(str(target_version or ""))
    ready_version_pattern = shlex.quote(
        r'"version"[[:space:]]*:[[:space:]]*"' + re.escape(str(target_version or "")) + '"'
    )
    ready_timeout = max(1, min(int(readiness_timeout), 120))
    return f"""#!/bin/sh
set -u
TARGET={t}
STAGED={s}
BACKUP={shlex.quote(str(backup_path))}
CLEANUP={c}
LOG={log_path}
HOST_PID={int(host_pid)}
SVC_PID={int(service_pid)}
READY_ENABLED={'true' if readiness_enabled else 'false'}
READY_PORTS={ready_ports}
READY_ROOT_IDENTITY={ready_root}
READY_VERSION={ready_version}
READY_VERSION_PATTERN={ready_version_pattern}
READY_TIMEOUT={ready_timeout}

write_log() {{
  printf '[%s] %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$1" >> "$LOG" 2>/dev/null || true
}}

wait_for_service() {{
  [ "$READY_ENABLED" = true ] || return 0
  started=$(date +%s)
  while :; do
    elapsed=$(( $(date +%s) - started ))
    [ "$elapsed" -ge "$READY_TIMEOUT" ] && return 1
    for port in $READY_PORTS; do
      identity=$(/usr/bin/curl --noproxy '*' --fail --silent --show-error \\
        --connect-timeout 0.25 --max-time 1 \\
        "http://127.0.0.1:$port/api/identity" 2>/dev/null || true)
      if printf '%s' "$identity" | /usr/bin/grep -Eq '"root_identity"[[:space:]]*:[[:space:]]*"'$READY_ROOT_IDENTITY'"'; then
        if [ -z "$READY_VERSION" ] || printf '%s' "$identity" | /usr/bin/grep -Eq "$READY_VERSION_PATTERN"; then
          return 0
        fi
      fi
      elapsed=$(( $(date +%s) - started ))
      [ "$elapsed" -ge "$READY_TIMEOUT" ] && return 1
    done
    sleep 0.25
  done
}}

swap_apps() {{
  "$1" -I -B -S -c '
import ctypes, os, sys
RENAME_SWAP = 0x00000002
libc = ctypes.CDLL(None, use_errno=True)
if libc.renamex_np(os.fsencode(sys.argv[1]), os.fsencode(sys.argv[2]), RENAME_SWAP):
    err = ctypes.get_errno()
    raise OSError(err, os.strerror(err))
' "$TARGET" "$BACKUP" 2>> "$LOG"
}}

restore_old_app() {{
  reason=$1
  write_log "$reason; restoring old application from $BACKUP"
  /usr/bin/pkill -TERM -f "$TARGET/Contents/MacOS/CampusKeep" 2>/dev/null || true
  sleep 0.5
  if swap_apps {shlex.quote(str(rollback_python))}; then
    rm -rf "$BACKUP"
    /usr/bin/open -n "$TARGET" >/dev/null 2>&1 || true
    write_log "rollback restored old application; backup contents returned to target"
    return 0
  fi
  write_log "rollback failed; backup retained at $BACKUP"
  return 1
}}

# 1. 先只向宿主 App 发 TERM，等待 Swift 宿主自行优雅关闭后端并释放锁，避免误触发宿主看门狗抢先重启
if [ "$HOST_PID" -gt 1 ]; then
  kill -TERM "$HOST_PID" 2>/dev/null || true
  i=0
  while [ $i -lt 24 ]; do
    if ! kill -0 "$HOST_PID" 2>/dev/null; then break; fi
    sleep 0.25
    i=$((i + 1))
  done
  if kill -0 "$HOST_PID" 2>/dev/null; then
    kill -KILL "$HOST_PID" 2>/dev/null || true
  fi
fi
# 宿主退出后再兜底清理残留的后端服务进程
if [ "$SVC_PID" -gt 1 ] && kill -0 "$SVC_PID" 2>/dev/null; then
  kill -TERM "$SVC_PID" 2>/dev/null || true
  j=0
  while [ $j -lt 16 ]; do
    if ! kill -0 "$SVC_PID" 2>/dev/null; then break; fi
    sleep 0.25
    j=$((j + 1))
  done
  if kill -0 "$SVC_PID" 2>/dev/null; then
    kill -KILL "$SVC_PID" 2>/dev/null || true
  fi
fi
sleep 0.5

# 2. 同卷暂存新版，原子交换后该位置即为旧包备份。
if [ -e "$BACKUP" ] || [ -L "$BACKUP" ]; then
  write_log "previous backup exists at $BACKUP; manual recovery required"
  exit 1
fi
if ! /usr/bin/ditto "$STAGED" "$BACKUP"; then
  write_log "staged application copy failed"
  rm -rf "$BACKUP"
  /usr/bin/open -n "$TARGET" >/dev/null 2>&1 || true
  exit 1
fi
/usr/bin/xattr -dr com.apple.quarantine "$BACKUP" 2>/dev/null || true

if swap_apps {shlex.quote(str(python))}; then
  if /usr/bin/open -n "$TARGET"; then
    write_log "launched updated application; checking local service readiness"
    if ! wait_for_service; then
      write_log "new local service readiness failed or timed out after {ready_timeout}s"
      if restore_old_app "new application did not become ready"; then exit 1; else exit 2; fi
    fi
    write_log "new local service passed readiness check"
    rm -rf "$BACKUP" "$CLEANUP"
    rm -f "$LOG"
    exit 0
  else
    if restore_old_app "new application launch failed"; then exit 1; else exit 2; fi
  fi
else
  write_log "atomic application swap failed; removing staged copy and keeping original"
  rm -rf "$BACKUP"
  /usr/bin/open -n "$TARGET" >/dev/null 2>&1 || true
  exit 1
fi
"""


def _ps_single_quote(text):
    """PowerShell 单引号字面量转义，免疫 %、$、中文路径与空格。"""
    return "'" + str(text).replace("'", "''") + "'"


def build_windows_apply_script(target_dir, staged_dir, exe_name, current_pid, cleanup_dir,
                               readiness_path=None, expected_version=None,
                               readiness_timeout=30, expected_root_identity=None):
    """生成仅替换受管单元、保留用户数据的 Windows 更新事务脚本。

    失败时只恢复本次成功备份的单元，并保留备份、暂存与日志供人工恢复。
    正式调用还会核对新进程 PID、运行状态文件及本地服务返回的目标版本。
    """
    t = _ps_single_quote(str(target_dir))
    s = _ps_single_quote(str(staged_dir))
    c = _ps_single_quote(str(cleanup_dir))
    e = _ps_single_quote(str(exe_name))
    backup = _ps_single_quote(f"{target_dir}.backup.{os.getpid()}")
    log_path = _ps_single_quote(str(Path(cleanup_dir).parent / f"apply_update_{os.getpid()}.log"))
    readiness_enabled = bool(readiness_path and expected_version)
    runtime_path = _ps_single_quote(str(readiness_path or ""))
    expected = _ps_single_quote(str(expected_version or ""))
    expected_root = _ps_single_quote(str(expected_root_identity or ""))
    ready_timeout = max(1, min(int(readiness_timeout), 120))
    return f"""$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$target = {t}
$staged = {s}
$cleanup = {c}
$backup = {backup}
$exeName = {e}
$logPath = {log_path}
$readinessPath = {runtime_path}
$expectedVersion = {expected}
$expectedRootIdentity = {expected_root}
$readinessEnabled = ${str(readiness_enabled).lower()}
$readinessTimeoutSeconds = {ready_timeout}
$targetPid = {int(current_pid)}
$movedUnits = @()

function Write-Log($msg) {{
  try {{ Add-Content -LiteralPath $logPath -Value ("[" + (Get-Date -Format 's') + "] " + $msg) -Encoding UTF8 }} catch {{}}
}}

Write-Log "updater started for pid=$targetPid target=$target"

for ($i = 0; $i -lt 40; $i++) {{
  if ($targetPid -le 1) {{ break }}
  $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
  if (-not $proc) {{ break }}
  Start-Sleep -Milliseconds 300
}}
if ($targetPid -gt 1) {{
  $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
  if ($proc) {{
    Write-Log "forcing exit of pid=$targetPid"
    try {{ Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue }} catch {{}}
    for ($j = 0; $j -lt 15; $j++) {{
      if (-not (Get-Process -Id $targetPid -ErrorAction SilentlyContinue)) {{ break }}
      Start-Sleep -Milliseconds 300
    }}
  }}
}}
Start-Sleep -Milliseconds 500

$targetExe = Join-Path $target $exeName
$targetInternal = Join-Path $target '_internal'
$stagedExe = Join-Path $staged $exeName
$stagedInternal = Join-Path $staged '_internal'
$backupExe = Join-Path $backup $exeName
$backupInternal = Join-Path $backup '_internal'

function Get-RestoreDigest($path) {{
  $sha = [System.Security.Cryptography.SHA256]::Create()
  try {{
    $stream = [System.IO.File]::OpenRead($path)
    try {{ return [Convert]::ToBase64String($sha.ComputeHash($stream)) }}
    finally {{ $stream.Dispose() }}
  }} finally {{ $sha.Dispose() }}
}}

function Assert-RestoreCopy($source, $destination) {{
  $original = Get-Item -LiteralPath $source -Force -ErrorAction Stop
  $copied = Get-Item -LiteralPath $destination -Force -ErrorAction Stop
  if ($original.PSIsContainer -ne $copied.PSIsContainer) {{ throw "rollback copy type mismatch: $source" }}
  if (-not $original.PSIsContainer) {{
    if ($original.Length -ne $copied.Length -or
        (Get-RestoreDigest $source) -cne
        (Get-RestoreDigest $destination)) {{
      throw "rollback copy content mismatch: $source"
    }}
    return
  }}
  $entries = @(Get-ChildItem -LiteralPath $source -Force -ErrorAction Stop)
  $copies = @(Get-ChildItem -LiteralPath $destination -Force -ErrorAction Stop)
  if ($entries.Count -ne $copies.Count) {{ throw "rollback copy entry mismatch: $source" }}
  foreach ($entry in $entries) {{
    Assert-RestoreCopy $entry.FullName (Join-Path $destination $entry.Name)
  }}
}}

function Test-NewInstanceReady($process) {{
  if (-not $readinessEnabled) {{ return $true }}
  $deadline = [DateTime]::UtcNow.AddSeconds($readinessTimeoutSeconds)
  while ([DateTime]::UtcNow -lt $deadline) {{
    try {{
      $process.Refresh()
      if ($process.HasExited) {{
        Write-Log "new process exited before service readiness (code=$($process.ExitCode))"
        return $false
      }}
      if (Test-Path -LiteralPath $readinessPath) {{
        $runtime = Get-Content -LiteralPath $readinessPath -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
        $port = 0
        $runtimePid = 0
        if ([int]::TryParse([string]$runtime.port, [ref]$port) -and
            [int]::TryParse([string]$runtime.pid, [ref]$runtimePid) -and
            $runtimePid -eq $process.Id -and $port -ge 1 -and $port -le 65535) {{
          $rootIdentity = $expectedRootIdentity
          if (-not $rootIdentity) {{ $rootIdentity = [string]$runtime.root_identity }}
          if ($rootIdentity -cnotmatch '^[0-9a-f]{{64}}$' -or
              [string]$runtime.root_identity -cne $rootIdentity) {{ throw 'readiness root identity mismatch' }}
          $request = [System.Net.HttpWebRequest]::Create("http://127.0.0.1:$port/api/identity")
          $request.Proxy = $null
          $request.Timeout = 1200
          $request.ReadWriteTimeout = 1200
          $request.KeepAlive = $false
          $response = $request.GetResponse()
          try {{
            $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
            try {{ $identity = $reader.ReadToEnd() | ConvertFrom-Json -ErrorAction Stop }} finally {{ $reader.Dispose() }}
          }} finally {{ $response.Dispose() }}
          $process.Refresh()
          if (-not $process.HasExited -and
              [string]$identity.application -ceq 'CampusKeep' -and
              [string]$identity.root_identity -ceq $rootIdentity -and
              [string]$identity.version -ceq $expectedVersion) {{
            Write-Log "new local service ready pid=$($process.Id) version=$($identity.version)"
            return $true
          }}
          Write-Log "readiness identity/version mismatch expected=$expectedVersion actual=$($identity.version)"
        }}
      }}
    }} catch {{
      # Runtime JSON 与 HTTP 监听启动期间可能短暂不可用；继续有界探测。
    }}
    Start-Sleep -Milliseconds 250
  }}
  Write-Log "new local service readiness timed out after $readinessTimeoutSeconds seconds"
  return $false
}}

# 所有占用空间的复制都在移走旧版之前完成，包括回滚后须独立保留的旧版副本。
$newStage = "$target.new.$([Guid]::NewGuid().ToString('N'))"
$restoreStage = Join-Path $newStage 'restore'
$failedStage = Join-Path $newStage 'failed'
$newInternal = Join-Path $newStage '_internal'
$newExe = Join-Path $newStage $exeName

function Write-RollbackIncomplete($reason, $detail) {{
  Write-Log "rollback_incomplete: $detail; backup=$backup; recovery materials retained; launch suppressed"
  try {{
    $diagnostic = @(
      'rollback_incomplete: Do not launch CampusKeep. / 回滚未完成，请勿启动 CampusKeep。',
      "Backup path / 完整备份路径（如有）: $backup",
      'Keep the backup and restore/failed stages for manual or next recovery. / 请保留备份及恢复暂存区，供人工或下次恢复。',
      "Reason / 原因: $reason; $detail"
    ) -join [Environment]::NewLine
    $candidate = Join-Path $target 'rollback-recovery-needed.txt'
    while ($true) {{
      try {{
        $stream = [System.IO.File]::Open($candidate, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        break
      }} catch [System.IO.IOException] {{
        if (-not (Test-Path -LiteralPath $candidate)) {{ throw }}
        $candidate = Join-Path $target ("rollback-recovery-needed.$PID." + [Guid]::NewGuid().ToString('N') + '.txt')
      }}
    }}
    try {{
      $bytes = [System.Text.Encoding]::UTF8.GetBytes($diagnostic + [Environment]::NewLine)
      $stream.Write($bytes, 0, $bytes.Length)
    }} finally {{
      $stream.Dispose()
    }}
  }} catch {{
    Write-Log ("rollback_incomplete: recovery marker write failed; backup=" + $backup + "; " + $_.Exception.Message)
  }}
}}

if (Test-Path -LiteralPath $backup) {{
  Write-Log "previous backup exists at $backup; manual recovery required"
  Write-RollbackIncomplete 'previous backup exists' 'previous backup exists; manual recovery required'
  exit 2
}}
try {{
  $createdStage = New-Item -ItemType Directory -Path $newStage
  & robocopy $stagedInternal $newInternal /E /R:3 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
  if ($LASTEXITCODE -ge 8) {{ throw "staging _internal failed with exit code $LASTEXITCODE" }}
  Copy-Item -LiteralPath $stagedExe -Destination $newExe -ErrorAction Stop
  Assert-RestoreCopy $stagedInternal $newInternal
  Assert-RestoreCopy $stagedExe $newExe

  New-Item -ItemType Directory -Path $restoreStage, $failedStage | Out-Null
  foreach ($unit in @('_internal', $exeName)) {{
    $savedUnit = Join-Path $target $unit
    if (Test-Path -LiteralPath $savedUnit) {{
      $restoreUnit = Join-Path $restoreStage $unit
      Copy-Item -LiteralPath $savedUnit -Destination $restoreUnit -Recurse -Force -ErrorAction Stop
      Assert-RestoreCopy $savedUnit $restoreUnit
    }}
  }}
  New-Item -ItemType Directory -Path $backup | Out-Null
}} catch {{
  Write-Log ("staging failed; targets untouched: " + $_.Exception.Message)
  if ($createdStage) {{ Remove-Item -LiteralPath $newStage -Recurse -Force -ErrorAction SilentlyContinue }}
  Start-Process -FilePath $targetExe -WorkingDirectory $target
  exit 1
}}

function Invoke-Rollback($reason) {{
  Write-Log ("$reason; rolling back from $backup")
  if (-not (Test-Path -LiteralPath $backup)) {{
    Write-Log "transaction backup unavailable at $backup; preserving recovery materials"
    Write-RollbackIncomplete $reason 'transaction backup unavailable'
    return $false
  }}
  if ($movedUnits.Count -eq 0) {{
    Write-Log "no completed unit backup; preserving possible partial move for manual recovery"
    Write-RollbackIncomplete $reason 'no completed unit backup'
    return $false
  }}
  try {{
    # 先检查全部已接管单元的备份与预暂存副本逐字节完整，避免发现损坏或缺失前就破坏当前目标。
    foreach ($unit in $movedUnits) {{
      $backupUnit = Join-Path $backup $unit
      if (-not (Test-Path -LiteralPath $backupUnit)) {{
        throw "rollback backup missing for $unit"
      }}
    }}
    foreach ($unit in $movedUnits) {{
      $backupUnit = Join-Path $backup $unit
      $stagedUnit = Join-Path $restoreStage $unit
      try {{
        if (-not (Test-Path -LiteralPath $stagedUnit)) {{
          throw "rollback restore stage missing for $unit"
        }}
        Assert-RestoreCopy $backupUnit $stagedUnit
      }} catch {{
        Write-Log ("rollback error verifying unit " + $unit + ": " + $_.Exception.Message)
        Write-Log "rollback staging failed; targets untouched; backup and stages retained"
        Write-RollbackIncomplete $reason 'rollback staging failed; targets untouched'
        return $false
      }}
    }}
    # 已存在的文件用内核单步替换；目录用同卷重命名，失败仍继续其余单元。
    $restored = $true
    foreach ($unit in $movedUnits) {{
      $targetUnit = Join-Path $target $unit
      $stagedUnit = Join-Path $restoreStage $unit
      $failedUnit = Join-Path $failedStage $unit
      try {{
        if (Test-Path -LiteralPath $targetUnit) {{
          if (-not (Get-Item -LiteralPath $stagedUnit -Force -ErrorAction Stop).PSIsContainer) {{
            [System.IO.File]::Replace($stagedUnit, $targetUnit, $failedUnit, $true)
          }} else {{
            Move-Item -LiteralPath $targetUnit -Destination $failedUnit -ErrorAction Stop
            Move-Item -LiteralPath $stagedUnit -Destination $targetUnit -ErrorAction Stop
          }}
        }} else {{
          Move-Item -LiteralPath $stagedUnit -Destination $targetUnit -ErrorAction Stop
        }}
        Assert-RestoreCopy (Join-Path $backup $unit) $targetUnit
        Write-Log "rollback restored unit $unit"
      }} catch {{
        Write-Log ("rollback error replacing unit " + $unit + ": " + $_.Exception.Message)
        # 只允许以已校验旧版补偿空位，绝不把已知损坏的新版残骸放回当成恢复成功。
        $compensated = $false
        try {{
          if (-not (Test-Path -LiteralPath $targetUnit) -and (Test-Path -LiteralPath $stagedUnit)) {{
            Assert-RestoreCopy (Join-Path $backup $unit) $stagedUnit
            Move-Item -LiteralPath $stagedUnit -Destination $targetUnit -ErrorAction Stop
            Assert-RestoreCopy (Join-Path $backup $unit) $targetUnit
            $compensated = $true
            Write-Log "rollback restored unit $unit by verified-stage compensation"
          }}
        }} catch {{
          Write-Log ("rollback error compensating unit " + $unit + ": " + $_.Exception.Message)
        }}
        if (-not $compensated) {{ $restored = $false }}
      }}
    }}
    if (-not $restored) {{
      Write-Log "rollback incomplete; backup and stages retained; launch suppressed"
      Write-RollbackIncomplete $reason 'managed unit replacement or compensation failed'
      return $false
    }}

    # 所有单元换入成功后才清理临时区，保留独立备份。
    try {{ Remove-Item -LiteralPath $newStage -Recurse -Force -ErrorAction Stop }} catch {{
      Write-RollbackIncomplete $reason 'stage cleanup failed'
      return $false
    }}
    Write-Log "rollback restored managed units; backup retained"
    if (Test-Path -LiteralPath $targetExe) {{
      Start-Process -FilePath $targetExe -WorkingDirectory $target
    }}
    return $true
  }} catch {{
    Write-Log ("rollback error: " + $_.Exception.Message)
    Write-RollbackIncomplete $reason $_.Exception.Message
    return $false
  }}
}}

try {{
  # 1. 仅原子移走受管单元（CampusKeep.exe 与 _internal），保留同级 campuskeep-base-dir.txt 及用户数据，彻底消除新旧 DLL 混版
  if (Test-Path -LiteralPath $targetInternal) {{
    Move-Item -LiteralPath $targetInternal -Destination $backupInternal -Force
    $movedUnits += '_internal'
  }}
  if (Test-Path -LiteralPath $targetExe) {{
    Move-Item -LiteralPath $targetExe -Destination $backupExe -Force
    $movedUnits += $exeName
  }}

  # 2. 同卷重命名已校验的新版，失败时直接换回提前备好的旧版。
  [System.IO.Directory]::Move($newInternal, $targetInternal)
  [System.IO.File]::Move($newExe, $targetExe)

  # 3. 先确认新进程短暂存活，再在生产调用中验收它自己的本地服务和版本身份。
  Write-Log "launching updated exe: $targetExe"
  $started = Start-Process -FilePath $targetExe -WorkingDirectory $target -PassThru
  Start-Sleep -Milliseconds 1500
  if (-not $started -or $started.HasExited) {{
    $code = if ($started) {{ $started.ExitCode }} else {{ 'null' }}
    $ok = Invoke-Rollback "new exe exited prematurely (code=$code)"
    if (-not $ok) {{ exit 2 }}
    exit 1
  }}
  if (-not (Test-NewInstanceReady $started)) {{
    $ok = Invoke-Rollback "new local service readiness failed or timed out"
    if (-not $ok) {{ exit 2 }}
    exit 1
  }}
  if ($readinessEnabled) {{
    Write-Log "update succeeded new_pid=$($started.Id); local service readiness verified"
  }} else {{
    Write-Log "update succeeded new_pid=$($started.Id); application readiness not verified"
  }}
  Remove-Item -LiteralPath $newStage -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $cleanup -Recurse -Force -ErrorAction SilentlyContinue
  try {{ Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue }} catch {{}}
  exit 0
}} catch {{
  $ok = Invoke-Rollback ("unexpected error: " + $_.Exception.Message)
  if (-not $ok) {{ exit 2 }}
  exit 1
}}
"""


class AppUpdater:
    """管理软件内版本检测、用户可选更新策略以及跨平台一键下载安装。"""

    def __init__(self, wb, allow_network_ctx, launch_guard_setter):
        self.wb = wb
        self.private_dir = Path(wb.root).parent
        self.allow_network_ctx = allow_network_ctx
        self.launch_guard_setter = launch_guard_setter
        self._lock = threading.Lock()
        self._staged = None  # {"version", "staged_path", "cleanup_dir", "target"}
        self._state = {
            "current_version": settings.VERSION,
            "policy": self.policy(),
            "status": "idle",  # idle|checking|up_to_date|available|downloading|verifying|ready|applying|failed
            "available": False,
            "latest_version": None,
            "release_url": f"https://github.com/{GITHUB_REPO}/releases/latest",
            "release_notes": "",
            "asset_name": expected_asset_name(),
            "download_url": None,
            "sha256": None,
            "progress_bytes": 0,
            "total_bytes": 0,
            "progress_percent": 0,
            "message": "",
            "checked_at": None,
            "install_target": detect_install_target(),
        }

    def policy(self):
        try:
            with self.wb.lock:
                val = self.wb.store.setting("app_update_policy", DEFAULT_UPDATE_POLICY)
            if val in UPDATE_POLICIES:
                return val
        except Exception:
            pass
        return DEFAULT_UPDATE_POLICY

    def set_policy(self, new_policy):
        if new_policy not in UPDATE_POLICIES:
            raise ValueError("invalid_update_policy")
        with self.wb.lock:
            self.wb.store.set_setting("app_update_policy", new_policy)
        with self._lock:
            self._state["policy"] = new_policy
        return self.snapshot()

    def snapshot(self):
        with self._lock:
            snap = dict(self._state)
        snap["policy"] = self.policy()
        snap["current_version"] = settings.VERSION
        return snap

    def _update(self, **kwargs):
        with self._lock:
            self._state.update(kwargs)

    def _fetch_latest_release_via_redirect(self):
        """当 GitHub 匿名 REST API 触发 60 次/小时限流（403/429）时，回退通过不计限流的 releases/latest 网页 302 跳转获取最新版本号与官方安装包。"""
        from platform_compat import safe_proxy_handler
        latest_web = f"https://github.com/{GITHUB_REPO}/releases/latest"
        req = urllib.request.Request(latest_web, headers={"User-Agent": f"CampusKeep/{settings.VERSION}"})
        opener = urllib.request.build_opener(safe_proxy_handler(latest_web))
        with opener.open(req, timeout=15) as resp:
            final_url = str(resp.geturl() or latest_web)
        m = re.search(r"/releases/tag/([^/?#]+)", final_url)
        if not m:
            raise RuntimeError("release_tag_not_found")
        tag = m.group(1).strip()
        latest_ver = tag.lstrip("vV")
        asset_wanted = expected_asset_name()
        download_url = f"https://github.com/{GITHUB_REPO}/releases/download/{tag}/{asset_wanted}" if asset_wanted else None
        expected_sha = None
        for name in CHECKSUM_NAMES if asset_wanted else ():
            checksum_url = f"https://github.com/{GITHUB_REPO}/releases/download/{tag}/{name}"
            try:
                _validate_download_url(checksum_url)
                creq = urllib.request.Request(checksum_url, headers={"User-Agent": f"CampusKeep/{settings.VERSION}"})
                copener = urllib.request.build_opener(safe_proxy_handler(checksum_url))
                with copener.open(creq, timeout=15) as cresp:
                    sums = parse_sha256sums(cresp.read().decode("utf-8", errors="replace"))
                expected_sha = sums.get(asset_wanted)
                if not expected_sha:
                    raise RuntimeError("update_checksum_missing")
                break
            except urllib.error.HTTPError as err:
                if err.code != 404:
                    raise
        safe_release_url = final_url if str(final_url).startswith("https://") else f"https://github.com/{GITHUB_REPO}/releases/latest"
        return {
            "latest_version": latest_ver,
            "release_url": safe_release_url,
            "release_notes": "",
            "download_url": download_url,
            "total_bytes": 0,
            "sha256": expected_sha,
        }

    def _fetch_latest_release(self):
        from platform_compat import safe_proxy_handler
        req = urllib.request.Request(
            LATEST_RELEASE_API,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"CampusKeep/{settings.VERSION}",
            },
        )
        opener = urllib.request.build_opener(safe_proxy_handler(LATEST_RELEASE_API))
        try:
            with opener.open(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if err.code in (403, 429):
                return self._fetch_latest_release_via_redirect()
            raise
        tag = str(data.get("tag_name") or "").strip()
        latest_ver = tag.lstrip("vV")
        raw_release_url = str(data.get("html_url") or "")
        release_url = raw_release_url if raw_release_url.startswith("https://") else f"https://github.com/{GITHUB_REPO}/releases/latest"
        notes = str(data.get("body") or "").strip()[:1200]
        asset_wanted = expected_asset_name()
        download_url = None
        checksum_url = None
        total_bytes = 0
        for asset in data.get("assets") or []:
            name = str(asset.get("name") or "")
            url = str(asset.get("browser_download_url") or "")
            if asset_wanted and name == asset_wanted:
                download_url = url
                total_bytes = int(asset.get("size") or 0)
            elif name in CHECKSUM_NAMES:
                checksum_url = url
        expected_sha = None
        if checksum_url and asset_wanted:
            _validate_download_url(checksum_url)
            creq = urllib.request.Request(checksum_url, headers={"User-Agent": f"CampusKeep/{settings.VERSION}"})
            copener = urllib.request.build_opener(safe_proxy_handler(checksum_url))
            with copener.open(creq, timeout=15) as cresp:
                sums = parse_sha256sums(cresp.read().decode("utf-8", errors="replace"))
            expected_sha = sums.get(asset_wanted)
            if not expected_sha:
                raise RuntimeError("update_checksum_missing")
        return {
            "latest_version": latest_ver,
            "release_url": release_url,
            "release_notes": notes,
            "download_url": download_url,
            "total_bytes": total_bytes,
            "sha256": expected_sha,
        }

    def check(self, manual=False):
        pol = self.policy()
        if not manual and pol == "manual":
            return self.snapshot()
        with self._lock:
            if self._state["status"] in ("checking", "downloading", "verifying", "applying"):
                return dict(self._state)
            self._state.update(status="checking", message="正在检查是否有新版本…")

        def worker():
            try:
                with self.allow_network_ctx():
                    info = self._fetch_latest_release()
                newer = bool(info["latest_version"]) and is_newer_version(info["latest_version"], settings.VERSION)
                now_ts = int(time.time())
                if newer:
                    self._update(
                        status="available",
                        available=True,
                        latest_version=info["latest_version"],
                        release_url=info["release_url"],
                        release_notes=info["release_notes"],
                        download_url=info["download_url"],
                        total_bytes=info["total_bytes"],
                        sha256=info["sha256"],
                        checked_at=now_ts,
                        message=f"发现新版本 v{info['latest_version']}（当前 v{settings.VERSION}）",
                    )
                    # 若用户主动选择了「自动下载更新」且支持原地更新，则后台自动下载并校验就绪
                    if not manual and self.policy() == "auto_install" and info.get("download_url") and self._state["install_target"].get("supported"):
                        self.download_and_stage(auto_apply=False)
                else:
                    self._update(
                        status="up_to_date",
                        available=False,
                        latest_version=info["latest_version"] or settings.VERSION,
                        release_url=info["release_url"],
                        release_notes=info["release_notes"],
                        checked_at=now_ts,
                        message=f"当前已是最新版本 v{settings.VERSION}。",
                    )
            except Exception as err:
                # 自动后台检查失败时静默退回 idle，不打扰用户；手动检查展示友好提示
                if manual:
                    self._update(
                        status="failed",
                        checked_at=int(time.time()),
                        message="暂时无法连接更新服务器，请检查网络后重试。",
                    )
                else:
                    self._update(status="idle", message="")

        threading.Thread(target=worker, daemon=True).start()
        return self.snapshot()

    def download_and_stage(self, auto_apply=True):
        should_apply_ready = False
        with self._lock:
            st = dict(self._state)
            if st["status"] in ("downloading", "verifying", "applying"):
                return st
            # 若已完成下载与校验就绪且此次要求立即应用，先释放锁再执行替换重启，避免不可重入锁自锁
            if st["status"] == "ready" and self._staged and auto_apply:
                should_apply_ready = True
            else:
                if not st.get("available") or not st.get("download_url"):
                    raise ValueError("update_not_available")
                if not st["install_target"].get("supported"):
                    raise ValueError(st["install_target"].get("reason") or "update_inplace_unsupported")
                download_url = _validate_download_url(st["download_url"])
                expected_sha = st.get("sha256")
                target_ver = st.get("latest_version")
                target_info = dict(st["install_target"])
                self._state.update(
                    status="downloading",
                    progress_bytes=0,
                    progress_percent=0,
                    message=f"正在下载 v{target_ver} 安装包…",
                )
        if should_apply_ready:
            return self.apply_staged()

        def worker():
            stage_root = None
            try:
                stage_parent = self.private_dir / "tmp"
                stage_parent.mkdir(parents=True, exist_ok=True)
                stage_root = Path(tempfile.mkdtemp(prefix="update-stage-", dir=stage_parent))
                zip_path = stage_root / (expected_asset_name() or "update.zip")
                digest = hashlib.sha256()
                with self.allow_network_ctx():
                    from platform_compat import safe_proxy_handler
                    req = urllib.request.Request(download_url, headers={"User-Agent": f"CampusKeep/{settings.VERSION}"})
                    opener = urllib.request.build_opener(safe_proxy_handler(download_url))
                    with opener.open(req, timeout=180) as resp, open(zip_path, "wb") as out:
                        total = int(resp.headers.get("Content-Length") or st.get("total_bytes") or 0)
                        downloaded = 0
                        last_report = 0.0
                        while True:
                            chunk = resp.read(131072)
                            if not chunk:
                                break
                            digest.update(chunk)
                            out.write(chunk)
                            downloaded += len(chunk)
                            now_m = time.monotonic()
                            if now_m - last_report >= 0.25:
                                last_report = now_m
                                pct = int(downloaded * 100 / total) if total > 0 else 0
                                mb_done = downloaded / (1024 * 1024)
                                mb_tot = total / (1024 * 1024) if total > 0 else 0
                                msg = (
                                    f"正在下载 v{target_ver}：{mb_done:.1f} / {mb_tot:.1f} MB ({pct}%)"
                                    if total > 0
                                    else f"正在下载 v{target_ver}：{mb_done:.1f} MB…"
                                )
                                self._update(progress_bytes=downloaded, total_bytes=total, progress_percent=pct, message=msg)

                if any(size > 0 and downloaded != size
                       for size in (total, int(st.get("total_bytes") or 0))):
                    raise RuntimeError("update_download_size_mismatch")
                self._update(status="verifying", progress_percent=100, message="正在校验安装包完整性与签名…")
                actual_sha = digest.hexdigest().lower()
                if expected_sha and actual_sha != expected_sha.lower():
                    raise RuntimeError("update_checksum_mismatch")

                unpack_dir = stage_root / "unpacked"
                _safe_extract_zip(zip_path, unpack_dir)
                try:
                    zip_path.unlink()
                except OSError:
                    pass

                if sys.platform == "darwin":
                    def _codesign_verify(app_bundle):
                        self.launch_guard_setter("updater_codesign_target", str(app_bundle))
                        try:
                            res = subprocess.run(
                                ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app_bundle)],
                                capture_output=True,
                                timeout=30,
                            )
                            if res.returncode != 0:
                                raise RuntimeError("update_signature_invalid")
                        finally:
                            self.launch_guard_setter("updater_codesign_target", None)

                    staged_path = validate_staged_macos_app(unpack_dir, target_ver, run_codesign=_codesign_verify)
                else:
                    staged_path = validate_staged_windows_dir(unpack_dir)

                with self._lock:
                    self._staged = {
                        "version": target_ver,
                        "staged_path": str(staged_path),
                        "cleanup_dir": str(stage_root),
                        "target": target_info,
                    }
                self._update(
                    status="ready",
                    message=f"新版本 v{target_ver} 已下载并校验通过，随时可点击重启完成更新。",
                )
                if auto_apply:
                    self.apply_staged()
            except Exception as err:
                # 已就绪安装包在助手启动失败后仍可重试；只清理未完成的下载。
                with self._lock:
                    staged_ready = self._staged and self._staged["cleanup_dir"] == str(stage_root)
                if stage_root is not None and not staged_ready:
                    shutil.rmtree(stage_root, ignore_errors=True)
                self._update(
                    status="failed",
                    message=str(err) or "update_download_failed",
                )

        threading.Thread(target=worker, daemon=True).start()
        return self.snapshot()

    def apply_staged(self):
        with self._lock:
            if self._state.get("status") == "applying":
                return dict(self._state)
            staged = dict(self._staged) if self._staged else None
            if not staged:
                raise ValueError("update_not_staged")
            target = staged["target"]
            if not target.get("supported"):
                raise ValueError(target.get("reason") or "update_inplace_unsupported")
            self._state.update(
                status="applying",
                message=f"正在应用 v{staged['version']} 并重启 CampusKeep…",
            )
            snap = dict(self._state)

        try:
            if sys.platform == "darwin":
                script_path = self.private_dir / "tmp" / f"apply_update_{os.getpid()}.sh"
                script_path.parent.mkdir(parents=True, exist_ok=True)
                script_text = build_macos_apply_script(
                    target_app=target["path"],
                    staged_app=staged["staged_path"],
                    host_pid=os.getppid(),
                    service_pid=os.getpid(),
                    cleanup_dir=staged["cleanup_dir"],
                    readiness_ports=(
                        getattr(self.wb, "port", None),
                        os.environ.get("CAMPUSKEEP_PORT"),
                        18474,
                        18591,
                    ),
                    expected_root_identity=hashlib.sha256(
                        str(Path(self.wb.root).resolve()).encode("utf-8")
                    ).hexdigest(),
                    target_version=staged["version"],
                )
                script_path.write_text(script_text, encoding="utf-8")
                os.chmod(script_path, 0o700)
                self.launch_guard_setter("updater_helper_script", str(script_path))
                try:
                    subprocess.Popen(
                        ["/bin/sh", str(script_path)],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                        close_fds=True,
                    )
                finally:
                    self.launch_guard_setter("updater_helper_script", None)
            elif sys.platform == "win32":
                script_path = self.private_dir / "tmp" / f"apply_update_{os.getpid()}.ps1"
                script_path.parent.mkdir(parents=True, exist_ok=True)
                exe_name = Path(target.get("exe_path") or "CampusKeep.exe").name
                script_text = build_windows_apply_script(
                    target_dir=target["path"],
                    staged_dir=staged["staged_path"],
                    exe_name=exe_name,
                    current_pid=os.getpid(),
                    cleanup_dir=staged["cleanup_dir"],
                    readiness_path=self.private_dir / "logs" / "runtime.json",
                    expected_version=staged["version"],
                    expected_root_identity=hashlib.sha256(
                        str(Path(self.wb.root).resolve()).encode("utf-8")
                    ).hexdigest(),
                )
                # UTF-8 with BOM 确保 Windows PowerShell 5.1 准确按 UTF-8 解析中文路径
                script_path.write_text(script_text, encoding="utf-8-sig")
                # 严禁混用互斥的 CREATE_NO_WINDOW | DETACHED_PROCESS，必须显式接管 stdio 并传 -NonInteractive -InputFormat None
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                from platform_compat import windows_system_exe
                ps_exe = windows_system_exe("powershell.exe")
                self.launch_guard_setter("updater_helper_script", str(script_path))
                try:
                    subprocess.Popen(
                        [ps_exe, "-NonInteractive", "-InputFormat", "None", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=flags,
                        close_fds=True,
                    )
                finally:
                    self.launch_guard_setter("updater_helper_script", None)
                # 仅在真实冻结应用运行时触发 1.2 秒后主动退出释放 exe/_internal 文件句柄（单测下绝不终止测试进程）
                if getattr(sys, "frozen", False):
                    def _graceful_exit():
                        time.sleep(1.2)
                        try:
                            self.wb.closed = True
                        except Exception:
                            pass
                        os._exit(0)
                    threading.Thread(target=_graceful_exit, daemon=True, name="campuskeep-updater-exit").start()
        except Exception as exc:
            self._update(status="failed", message=f"启动更新助手失败：{exc}")
            raise
        return snap
