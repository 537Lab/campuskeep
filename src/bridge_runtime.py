"""Optional, non-deleting rclone transport; no cloud credentials in this project."""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import getproxies

from platform_compat import atomic_replace_with_retry, safe_chmod, safe_http_proxies
from power_state import Deferred, ensure_awake
import settings


def validate_remote(remote):
    if not isinstance(remote, str) or not re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*:[^\r\n\x00]*", remote):
        raise ValueError("cloud_remote_invalid")


def _binary():
    configured = settings.load_config().get("cloud_adapter", {}).get("rclone_bin")
    candidates = [
        str(settings.expand_user_path(configured)) if isinstance(configured, str) and configured.strip() else None,
        shutil.which("rclone"),
        "/opt/homebrew/bin/rclone",
        "/usr/local/bin/rclone",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise FileNotFoundError("rclone_not_installed")


def _environment():
    env = os.environ.copy()
    try:
        cloud = settings.load_config().get("cloud_adapter", {})
    except Exception:
        cloud = {}
    config_file = cloud.get("rclone_config")
    if config_file:
        env["RCLONE_CONFIG"] = str(settings.expand_user_path(config_file))
    if cloud.get("encrypted_config"):
        helper = Path(__file__).with_name("rclone_password.py")
        command = [sys.executable, str(helper)]
        env["RCLONE_PASSWORD_COMMAND"] = (subprocess.list2cmdline(command) if sys.platform == "win32"
                                          else " ".join(shlex.quote(arg) for arg in command))
    proxies = safe_http_proxies("https://www.googleapis.com") or {}
    if not proxies:
        for scheme, url in getproxies().items():
            if scheme in ("http", "https") and url and not str(url).lower().startswith("socks"):
                proxies[scheme] = url
    for scheme, url in proxies.items():
        if scheme in ("http", "https") and url:
            env[scheme + "_proxy"] = url
            env[scheme.upper() + "_PROXY"] = url
    # 确保本机回环 OAuth 回调（127.0.0.1:53682）永远绕过代理
    existing_no = [x.strip() for x in (env.get("NO_PROXY") or env.get("no_proxy") or "").split(",") if x.strip()]
    for host in ("127.0.0.1", "localhost", "::1"):
        if host not in existing_no:
            existing_no.append(host)
    merged_no = ",".join(existing_no)
    env["NO_PROXY"] = merged_no
    env["no_proxy"] = merged_no
    return env


def _progress(stderr, operation):
    stats = {}
    allowed = {"bytes", "checks", "elapsedTime", "errors", "eta", "listed", "speed", "totalBytes", "totalChecks", "totalTransfers", "transfers"}
    for line in stderr.decode("utf-8", errors="replace").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and isinstance(item.get("stats"), dict):
            stats = {k: v for k, v in item["stats"].items() if k in allowed and (v is None or isinstance(v, (int, float, bool)))}
    if stats:
        target = settings.data_root() / "CLOUD_PROGRESS.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps({"unix_time": time.time(), "operation": operation, "stats": stats}), encoding="utf-8")
        safe_chmod(tmp, 0o600)
        atomic_replace_with_retry(tmp, target)


def run(args, timeout=1800, profile=None):
    """Run one rclone command, terminating it when the laptop suspends."""
    del profile  # retained for compatibility with the original adapter API
    if args[0] in ("lsf", "mkdir", "about"):
        validate_remote(args[1])
    elif args[0] in ("copy", "check", "copyto"):
        validate_remote(args[2])
    ensure_awake()
    watched = args[0] in ("copy", "check")
    command = [_binary(), *args]
    if watched:
        command += ["--use-json-log", "--stats", "3s", "--stats-log-level", "NOTICE"]
    deadline = time.monotonic() + timeout
    popen_kwargs = {}
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with subprocess.Popen(command, env=_environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kwargs) as proc:
        while True:
            try:
                ensure_awake()
            except Deferred:
                proc.terminate()
                try:
                    proc.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                proc.kill()
                _, err = proc.communicate()
                if watched:
                    _progress(err, args[0])
                raise subprocess.TimeoutExpired("rclone operation", timeout)
            try:
                out, err = proc.communicate(timeout=min(10, remaining))
                if watched:
                    _progress(err, args[0])
                return subprocess.CompletedProcess("rclone operation", proc.returncode, out, err)
            except subprocess.TimeoutExpired as error:
                if watched:
                    _progress(error.stderr or b"", args[0])
