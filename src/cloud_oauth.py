"""面向普通学生的零命令行 Google Drive / OneDrive 一键登录授权与云盘引擎管理。"""
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

RCLONE_VERSION = "v1.76.0"

# 官方 rclone 稳定版下载直链与 SHA-256 校验和（严格白名单）
RCLONE_RELEASES = {
    ("darwin", "arm64"): (
        f"https://downloads.rclone.org/{RCLONE_VERSION}/rclone-{RCLONE_VERSION}-osx-arm64.zip",
        "e72dc90b70f4947a7b72b61bde4a4fbba5777b2874fb448951ffdde67ebd0ab7",
        "rclone",
    ),
    ("darwin", "x86_64"): (
        f"https://downloads.rclone.org/{RCLONE_VERSION}/rclone-{RCLONE_VERSION}-osx-amd64.zip",
        "4f5835733d52b818340f97b1fc0348a70461534d123363a183ca2b660219595a",
        "rclone",
    ),
    ("win32", "amd64"): (
        f"https://downloads.rclone.org/{RCLONE_VERSION}/rclone-{RCLONE_VERSION}-windows-amd64.zip",
        "8b4fd2737ade4e70c057ef4a49deb7cffe94b0fb9d7587c189d149823f21a1dc",
        "rclone.exe",
    ),
}

PROVIDER_SPECS = {
    "google_drive": {
        "remote_name": "campuskeep_gdrive",
        "rclone_type": "drive",
        "extra_args": ["scope=drive.file", "config_is_local=true"],
        "target_folder": "CampusKeep",
        "label": "Google Drive",
    },
    "onedrive": {
        "remote_name": "campuskeep_onedrive",
        "rclone_type": "onedrive",
        "extra_args": ["config_is_local=true"],
        "target_folder": "CampusKeep",
        "label": "OneDrive",
    },
    "dropbox": {
        "remote_name": "campuskeep_dropbox",
        "rclone_type": "dropbox",
        "extra_args": ["config_is_local=true"],
        "target_folder": "CampusKeep",
        "label": "Dropbox",
    },
    "box": {
        "remote_name": "campuskeep_box",
        "rclone_type": "box",
        "extra_args": ["config_is_local=true"],
        "target_folder": "CampusKeep",
        "label": "Box",
    },
}

AUTH_URL_RE = re.compile(r"(http://127\.0\.0\.1:\d+/auth[^\s\"'<>]*)")


def _platform_key():
    if sys.platform == "darwin":
        arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
        return ("darwin", arch)
    if sys.platform == "win32":
        return ("win32", "amd64")
    return None


def managed_rclone_path(private_dir):
    """返回保存在用户隔离目录内的托管 rclone 二进制路径（随版本升级自动保留）。"""
    exe = "rclone.exe" if sys.platform == "win32" else "rclone"
    return Path(private_dir) / "bin" / exe


def managed_rclone_config(private_dir):
    """返回保存在用户隔离目录内、位于 data/ 之外的私有 rclone.conf 路径。"""
    return Path(private_dir) / "rclone.conf"


def find_existing_rclone(private_dir):
    """优先查找托管目录与系统已安装的 rclone 二进制。"""
    candidates = [
        managed_rclone_path(private_dir),
        shutil.which("rclone"),
        "/opt/homebrew/bin/rclone",
        "/usr/local/bin/rclone",
    ]
    for item in candidates:
        if not item:
            continue
        p = Path(item)
        try:
            if p.is_file() and (sys.platform == "win32" or os.access(p, os.X_OK)):
                return p
        except OSError:
            continue
    return None


def ensure_rclone_binary(private_dir, on_progress=None):
    """若本机尚未安装 rclone，则从官方直链按平台下载、严格校验 SHA-256 并安装到私有目录。"""
    existing = find_existing_rclone(private_dir)
    if existing is not None:
        return existing

    key = _platform_key()
    if key not in RCLONE_RELEASES:
        raise RuntimeError("cloud_engine_unsupported_platform")
    url, expected_sha, binary_name = RCLONE_RELEASES[key]

    bin_dir = Path(private_dir) / "bin"
    bin_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp_zip = Path(private_dir) / "tmp" / f"rclone-{RCLONE_VERSION}.zip.part"
    tmp_zip.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = managed_rclone_path(private_dir)

    if on_progress:
        on_progress("正在自动准备云盘传输组件（约 18 MB，仅首次需要）…")

    digest = hashlib.sha256()
    try:
        from platform_compat import safe_proxy_handler
        req = urllib.request.Request(url, headers={"User-Agent": "CampusKeep-CloudSetup/6.10"})
        opener = urllib.request.build_opener(safe_proxy_handler(url))
        try:
            with opener.open(req, timeout=90) as resp, open(tmp_zip, "wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    digest.update(chunk)
                    out.write(chunk)
        except Exception:
            raise RuntimeError("cloud_engine_network_failed") from None
        actual_sha = digest.hexdigest().lower()
        if actual_sha != expected_sha.lower():
            raise RuntimeError("cloud_engine_checksum_mismatch")

        with zipfile.ZipFile(tmp_zip, "r") as zf:
            member = None
            for info in zf.infolist():
                if not info.is_dir() and Path(info.filename).name.lower() == binary_name.lower():
                    member = info
                    break
            if member is None:
                raise RuntimeError("cloud_engine_extract_failed")
            tmp_bin = target.with_suffix(".tmp")
            with zf.open(member, "r") as src, open(tmp_bin, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if sys.platform != "win32":
                os.chmod(tmp_bin, 0o700)
            os.replace(tmp_bin, target)
        return target
    finally:
        try:
            if tmp_zip.exists():
                tmp_zip.unlink()
        except OSError:
            pass


class CloudQuickConnect:
    """管理面向小白的一键浏览器 OAuth 登录连接 Google Drive / OneDrive 全流程。"""

    def __init__(self, wb, allow_network_ctx, allow_binary_setter, on_connected):
        import atexit
        self.wb = wb
        self.private_dir = Path(wb.root).parent
        self.allow_network_ctx = allow_network_ctx
        self.allow_binary_setter = allow_binary_setter
        self.on_connected = on_connected
        self._lock = threading.Lock()
        self._running = False
        self._proc = None
        self._state = {
            "status": "idle",
            "provider": None,
            "message": "",
            "auth_url": None,
            "started_at": None,
            "finished_at": None,
        }
        atexit.register(self.cancel)

    def snapshot(self):
        with self._lock:
            return dict(self._state)

    def _update(self, **kwargs):
        with self._lock:
            if self._state.get('status') != 'cancelled':
                self._state.update(kwargs)

    def cancel(self):
        with self._lock:
            proc = self._proc
            if self._state.get("status") in ("installing", "authorizing", "verifying"):
                self._state.update(
                    status="cancelled",
                    message="已取消云盘账号授权。",
                    auth_url=None,
                    finished_at=int(time.time()),
                )
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            except OSError:
                pass
        return self.snapshot()

    def start(self, provider, consent=False):
        if consent is not True:
            raise ValueError("cloud_consent_required")
        if provider not in PROVIDER_SPECS:
            raise ValueError("unsupported_cloud_adapter")
        spec = PROVIDER_SPECS[provider]
        with self._lock:
            if self._running:
                raise ValueError("cloud_quick_connect_already_running")
            self._running = True
            self._state = {
                "status": "installing",
                "provider": provider,
                "message": f"正在准备 {spec['label']} 一键连接…",
                "auth_url": None,
                "started_at": int(time.time()),
                "finished_at": None,
            }

        def worker():
            import bridge_runtime
            staging = None
            try:
                with self.allow_network_ctx():
                    rclone_bin = ensure_rclone_binary(
                        self.private_dir,
                        on_progress=lambda msg: self._update(status="installing", message=msg),
                    )
                # 检查是否已被用户中途取消
                if self.snapshot().get("status") == "cancelled":
                    return

                live_config = managed_rclone_config(self.private_dir)
                live_config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                # Isolate rclone's writes (including backups) until mkdir succeeds.
                staging = tempfile.TemporaryDirectory(dir=live_config.parent)
                cfg_file = Path(staging.name) / live_config.name
                cfg_file.touch(mode=0o600)
                if sys.platform != "win32":
                    os.chmod(cfg_file, 0o600)
                if live_config.is_file():
                    shutil.copyfile(live_config, cfg_file)
                env = bridge_runtime._environment()
                env["RCLONE_CONFIG"] = str(cfg_file)
                # 清理可能残留的加密密码环境变量，确保私有配置可读写
                env.pop("RCLONE_PASSWORD_COMMAND", None)

                cmd = [
                    str(rclone_bin),
                    "--config",
                    str(cfg_file),
                    "config",
                    "create",
                    spec["remote_name"],
                    spec["rclone_type"],
                    *spec["extra_args"],
                ]

                self._update(
                    status="authorizing",
                    message=f"正在打开浏览器登录你的 {spec['label']} 账号，请在浏览器中点击「允许」完成授权…",
                )

                self.allow_binary_setter(str(rclone_bin))
                popen_kwargs = {}
                if sys.platform == "win32":
                    popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = None
                reader = None
                try:
                    with self.allow_network_ctx():
                        if self.snapshot().get('status') == 'cancelled':
                            return
                        proc = subprocess.Popen(
                            cmd,
                            stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            bufsize=1,
                            env=env,
                            **popen_kwargs,
                        )
                        if proc.stdin:
                            proc.stdin.close()
                        with self._lock:
                            self._proc = proc
                        deadline = time.monotonic() + 300
                        captured_lines = []

                        def _drain_stdout():
                            if not proc.stdout:
                                return
                            for raw_line in proc.stdout:
                                text = raw_line.strip()
                                if not text:
                                    continue
                                captured_lines.append(text)
                                match = AUTH_URL_RE.search(text)
                                if match:
                                    self._update(
                                        auth_url=match.group(1),
                                        message=f"请在弹出的浏览器中登录 {spec['label']} 并点击「允许」（授权页显示开源传输组件 rclone，仅访问专属文件夹，若未弹出可点下方复制链接手动打开）。",
                                    )

                        reader = threading.Thread(target=_drain_stdout, daemon=True)
                        reader.start()
                        while proc.poll() is None:
                            if self.snapshot().get("status") == "cancelled":
                                try:
                                    proc.terminate()
                                except OSError:
                                    pass
                                break
                            if time.monotonic() > deadline:
                                try:
                                    proc.terminate()
                                    try:
                                        proc.wait(timeout=2)
                                    except subprocess.TimeoutExpired:
                                        proc.kill()
                                        proc.wait(timeout=2)
                                except OSError:
                                    pass
                                raise RuntimeError("cloud_oauth_timeout")
                            time.sleep(0.25)
                        rc = proc.wait(timeout=10)
                        reader.join(timeout=2)
                        with self._lock:
                            self._proc = None
                        if self.snapshot().get("status") == "cancelled":
                            return
                        if rc != 0:
                            joined = "\n".join(captured_lines).lower()
                            if "address already in use" in joined or "only one usage of each socket address" in joined:
                                raise RuntimeError("cloud_oauth_port_busy")
                            if any(k in joined for k in ("dial tcp", "eof", "timeout", "tls", "connection refused", "no such host")):
                                raise RuntimeError("cloud_oauth_network_failed")
                            raise RuntimeError("cloud_oauth_failed")
                finally:
                    if proc is not None:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=10)
                        if reader is not None:
                            reader.join(timeout=2)
                        if proc.stdout:
                            proc.stdout.close()
                    with self._lock:
                        self._proc = None

                self._update(
                    status="verifying",
                    auth_url=None,
                    message=f"授权成功！正在你的 {spec['label']} 中准备 {spec['target_folder']} 文件夹…",
                )

                remote_spec = f"{spec['remote_name']}:{spec['target_folder']}"
                with self.allow_network_ctx():
                    if self.snapshot().get('status') == 'cancelled':
                        return
                    mk = subprocess.run(
                        [str(rclone_bin), "--config", str(cfg_file), "mkdir", remote_spec],
                        input=b"",
                        capture_output=True,
                        timeout=60,
                        env=env,
                        **popen_kwargs,
                    )
                if mk.returncode != 0:
                    raise RuntimeError("cloud_remote_init_failed")
                if sys.platform != "win32":
                    os.chmod(cfg_file, 0o600)

                saved_cfg = {
                    "type": "rclone",
                    "provider": provider,
                    "remote": remote_spec,
                    "rclone_bin": str(rclone_bin),
                    "rclone_config": str(live_config),
                    "auto_upload": True,
                }
                # Commit under the lock, then let the callback acquire app locks.
                with self._lock:
                    if self._state.get('status') == 'cancelled':
                        return
                    os.replace(cfg_file, live_config)
                    self._state.update(
                        status="success",
                        auth_url=None,
                        message=f"已成功连接 {spec['label']}（目录：{spec['target_folder']}），后续同步将自动增量上传。",
                        finished_at=int(time.time()),
                    )
                self.on_connected(saved_cfg)
            except Exception as err:
                if self.snapshot().get("status") != "cancelled":
                    self._update(
                        status="failed",
                        auth_url=None,
                        message=str(err) or "cloud_oauth_failed",
                        finished_at=int(time.time()),
                    )
            finally:
                try:
                    if staging is not None:
                        staging.cleanup()
                finally:
                    self.allow_binary_setter(None)
                    with self._lock:
                        self._running = False

        threading.Thread(target=worker, daemon=True).start()
        return self.snapshot()
