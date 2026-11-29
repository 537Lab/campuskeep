"""CampusKeep 跨平台应用内安全自更新引擎（支持 macOS .app 与 Windows 便携包）。

核心安全与克制原则：
1. 支持三种用户可选策略：
   - 'auto_check'（默认推荐）：打开时自动检测并提示，用户点击后才下载更新；
   - 'auto_install'：检测到新版本后后台自动下载校验，就绪后提示一键重启替换；
   - 'manual'：纯手动，仅用户点击「检查更新」时联网，绝不后台检测。
2. 仅信任固定官方 GitHub 仓库（537Lab/campuskeep）的 HTTPS Release 资产，
   强制进行 SHA-256 校验（如 Release 提供 SHA256SUMS.txt）、完整资源结构核验与 macOS codesign 验签。
3. 原子备份替换 + 失败自动回滚：替换失败时立即恢复旧版，且绝不触碰用户独立数据目录与系统钥匙串。
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import settings

GITHUB_REPO = "537Lab/campuskeep"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
ALLOWED_DOWNLOAD_PREFIXES = (
    f"https://github.com/{GITHUB_REPO}/releases/download/",
    "https://objects.githubusercontent.com/",
    "https://release-assets.githubusercontent.com/",
)
UPDATE_POLICIES = ("auto_check", "auto_install", "manual")
DEFAULT_UPDATE_POLICY = "auto_check"


def parse_semver(value):
    """解析语义化版本号为三元组整数，例如 'v6.7.0' -> (6, 7, 0)。"""
    text = str(value or "").strip()
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    if not match:
        return (0, 0, 0)
    return tuple(int(part) for part in match.groups())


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
    """安全解压 ZIP：严格防御 Zip Slip 与符号链接逃逸，并完整还原 macOS/POSIX 符号链接与可执行权限位。"""
    import stat as _stat
    dest = Path(dest_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        entries = zf.infolist()
        for info in entries:
            member_path = (dest / info.filename).resolve()
            if not member_path.is_relative_to(dest):
                raise ValueError("update_unsafe_archive_path")
        for info in entries:
            if not info.filename or info.filename.startswith("__MACOSX/"):
                continue
            target = dest / info.filename
            unix_mode = (info.external_attr >> 16) & 0o177777
            if _stat.S_ISLNK(unix_mode):
                link_target = zf.read(info).decode("utf-8")
                if os.path.isabs(link_target):
                    raise ValueError("update_unsafe_symlink_target")
                resolved_link = (target.parent / link_target).resolve()
                if not resolved_link.is_relative_to(dest):
                    raise ValueError("update_unsafe_symlink_target")
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists() or target.is_symlink():
                    target.unlink()
                os.symlink(link_target, target)
            elif info.is_dir() or _stat.S_ISDIR(unix_mode):
                target.mkdir(parents=True, exist_ok=True)
                if sys.platform != "win32":
                    os.chmod(target, 0o755)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_fh, open(target, "wb") as dst_fh:
                    shutil.copyfileobj(src_fh, dst_fh)
                if sys.platform != "win32":
                    perm = unix_mode & 0o777
                    if perm:
                        os.chmod(target, 0o755 if (perm & 0o111) else 0o644)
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
        if not req.exists():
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


def build_macos_apply_script(target_app, staged_app, host_pid, service_pid, cleanup_dir):
    """生成带原子备份、自动回滚与清理 quarantine 的独立 macOS 替换重启脚本。"""
    t = shlex.quote(str(target_app))
    s = shlex.quote(str(staged_app))
    c = shlex.quote(str(cleanup_dir))
    backup = shlex.quote(f"{target_app}.backup.{os.getpid()}")
    return f"""#!/bin/sh
set -u
TARGET={t}
STAGED={s}
BACKUP={backup}
CLEANUP={c}
HOST_PID={int(host_pid)}
SVC_PID={int(service_pid)}

# 1. 请求当前宿主 App 优雅退出并等待进程与写锁完全释放
if [ "$HOST_PID" -gt 1 ]; then
  kill -TERM "$HOST_PID" 2>/dev/null || true
fi
i=0
while [ $i -lt 40 ]; do
  alive=0
  if [ "$HOST_PID" -gt 1 ] && kill -0 "$HOST_PID" 2>/dev/null; then alive=1; fi
  if [ "$SVC_PID" -gt 1 ] && kill -0 "$SVC_PID" 2>/dev/null; then alive=1; fi
  if [ "$alive" -eq 0 ]; then break; fi
  sleep 0.25
  i=$((i + 1))
done
if [ "$HOST_PID" -gt 1 ] && kill -0 "$HOST_PID" 2>/dev/null; then
  kill -KILL "$HOST_PID" 2>/dev/null || true
  sleep 0.5
fi

# 2. 原子备份旧版并写入已校验的新版，任何一步失败自动无损回滚
rm -rf "$BACKUP"
if ! mv "$TARGET" "$BACKUP"; then
  exit 1
fi

if /usr/bin/ditto "$STAGED" "$TARGET"; then
  /usr/bin/xattr -dr com.apple.quarantine "$TARGET" 2>/dev/null || true
  rm -rf "$BACKUP" "$CLEANUP"
  /usr/bin/open -n "$TARGET"
  exit 0
else
  rm -rf "$TARGET"
  mv "$BACKUP" "$TARGET"
  /usr/bin/open -n "$TARGET"
  exit 1
fi
"""


def _ps_single_quote(text):
    """PowerShell 单引号字面量转义，免疫 %、$、中文路径与空格。"""
    return "'" + str(text).replace("'", "''") + "'"


def build_windows_apply_script(target_dir, staged_dir, exe_name, current_pid, cleanup_dir):
    """生成支持中文路径、原子备份回滚与返回码校验的 Windows PowerShell 更新脚本。"""
    t = _ps_single_quote(str(target_dir))
    s = _ps_single_quote(str(staged_dir))
    c = _ps_single_quote(str(cleanup_dir))
    e = _ps_single_quote(str(exe_name))
    backup = _ps_single_quote(f"{target_dir}.backup.{os.getpid()}")
    log_path = _ps_single_quote(str(Path(cleanup_dir).parent / f"apply_update_{os.getpid()}.log"))
    return f"""$ErrorActionPreference = 'Stop'
$target = {t}
$staged = {s}
$cleanup = {c}
$backup = {backup}
$exeName = {e}
$logPath = {log_path}
$targetPid = {int(current_pid)}

function Write-Log($msg) {{
  try {{ Add-Content -LiteralPath $logPath -Value ("[" + (Get-Date -Format 's') + "] " + $msg) -Encoding UTF8 }} catch {{}}
}}

for ($i = 0; $i -lt 40; $i++) {{
  if ($targetPid -le 1) {{ break }}
  $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
  if (-not $proc) {{ break }}
  Start-Sleep -Milliseconds 500
}}
if ($targetPid -gt 1) {{
  $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
  if ($proc) {{
    try {{ Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue }} catch {{}}
    Start-Sleep -Seconds 1
  }}
}}

function Invoke-Rollback($reason) {{
  Write-Log ("$reason; rolling back from $backup")
  if (-not (Test-Path -LiteralPath $backup)) {{
    Write-Log "backup missing at $backup"
    return $false
  }}
  & robocopy $backup $target /E /IS /IT /R:3 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
  $rbCode = $LASTEXITCODE
  if ($rbCode -ge 8) {{
    Write-Log "rollback failed with exit code $rbCode; backup kept at $backup"
    return $false
  }}
  $exeFallback = Join-Path $target $exeName
  if (Test-Path -LiteralPath $exeFallback) {{
    try {{ Start-Process -FilePath $exeFallback }} catch {{}}
  }}
  return $true
}}

try {{
  if (Test-Path -LiteralPath $backup) {{
    Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
  }}
  # 1. 同卷备份当前受管旧版（保留原样直至新版成功启动，绝不误删安装目录中无关文件）
  & robocopy $target $backup /E /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
  if ($LASTEXITCODE -ge 8) {{
    Write-Log "backup failed with exit code $LASTEXITCODE"
    exit 1
  }}
  # 2. 覆盖写入已校验新版（不使用 /MIR，避免误删同目录无关文件；返回码 >= 8 判定失败并回滚）
  & robocopy $staged $target /E /IS /IT /R:3 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
  if ($LASTEXITCODE -ge 8) {{
    $ok = Invoke-Rollback "apply failed with exit code $LASTEXITCODE"
    if (-not $ok) {{ exit 2 }}
    exit 1
  }}
  # 3. 先启动新版进程并验证未立即闪退，再清理备份与 stage；缺失或闪退则回滚旧版
  $exePath = Join-Path $target $exeName
  if (-not (Test-Path -LiteralPath $exePath)) {{
    $ok = Invoke-Rollback "new exe missing at $exePath"
    if (-not $ok) {{ exit 2 }}
    exit 1
  }}
  $started = Start-Process -FilePath $exePath -PassThru
  Start-Sleep -Milliseconds 1200
  if (-not $started -or $started.HasExited) {{
    $code = if ($started) {{ $started.ExitCode }} else {{ 'null' }}
    $ok = Invoke-Rollback "new exe exited prematurely (code=$code)"
    if (-not $ok) {{ exit 2 }}
    exit 1
  }}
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
        with opener.open(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = str(data.get("tag_name") or "").strip()
        latest_ver = tag.lstrip("vV")
        release_url = str(data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases/latest")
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
            elif name in ("SHA256SUMS.txt", "SHA256SUMS"):
                checksum_url = url
        expected_sha = None
        if checksum_url and asset_wanted:
            try:
                _validate_download_url(checksum_url)
                creq = urllib.request.Request(checksum_url, headers={"User-Agent": f"CampusKeep/{settings.VERSION}"})
                copener = urllib.request.build_opener(safe_proxy_handler(checksum_url))
                with copener.open(creq, timeout=15) as cresp:
                    sums = parse_sha256sums(cresp.read().decode("utf-8", errors="replace"))
                expected_sha = sums.get(asset_wanted)
            except Exception:
                expected_sha = None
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
            stage_root = self.private_dir / "tmp" / f"update-stage-{target_ver}-{int(time.time())}"
            zip_path = stage_root / (expected_asset_name() or "update.zip")
            try:
                stage_root.mkdir(mode=0o700, parents=True, exist_ok=True)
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
                shutil.rmtree(stage_root, ignore_errors=True)
                self._update(
                    status="failed",
                    message=str(err) or "update_download_failed",
                )

        threading.Thread(target=worker, daemon=True).start()
        return self.snapshot()

    def apply_staged(self):
        with self._lock:
            staged = dict(self._staged) if self._staged else None
        if not staged:
            raise ValueError("update_not_staged")
        target = staged["target"]
        if not target.get("supported"):
            raise ValueError(target.get("reason") or "update_inplace_unsupported")

        self._update(status="applying", message=f"正在应用 v{staged['version']} 并重启 CampusKeep…")
        if sys.platform == "darwin":
            script_path = self.private_dir / "tmp" / f"apply_update_{os.getpid()}.sh"
            script_text = build_macos_apply_script(
                target_app=target["path"],
                staged_app=staged["staged_path"],
                host_pid=os.getppid(),
                service_pid=os.getpid(),
                cleanup_dir=staged["cleanup_dir"],
            )
            script_path.write_text(script_text, encoding="utf-8")
            os.chmod(script_path, 0o700)
            self.launch_guard_setter("updater_helper_script", str(script_path))
            try:
                subprocess.Popen(
                    ["/bin/sh", str(script_path)],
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
            )
            # UTF-8 with BOM 确保 Windows PowerShell 5.1 准确按 UTF-8 解析中文路径
            script_path.write_text(script_text, encoding="utf-8-sig")
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
            from platform_compat import windows_system_exe
            ps_exe = windows_system_exe("powershell.exe")
            self.launch_guard_setter("updater_helper_script", str(script_path))
            try:
                subprocess.Popen(
                    [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
                    creationflags=flags,
                    close_fds=True,
                )
            finally:
                self.launch_guard_setter("updater_helper_script", None)
        return self.snapshot()
