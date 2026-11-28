"""Optional, non-deleting rclone transport; no cloud credentials in this project."""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.request import getproxies

from power_state import Deferred, ensure_awake
import settings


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
    cloud = settings.load_config().get("cloud_adapter", {})
    config_file = cloud.get("rclone_config")
    if config_file:
        env["RCLONE_CONFIG"] = str(settings.expand_user_path(config_file))
    if cloud.get("encrypted_config"):
        helper = Path(__file__).with_name("rclone_password.py")
        env["RCLONE_PASSWORD_COMMAND"] = '/usr/bin/python3 "' + str(helper) + '"'
    for scheme, url in getproxies().items():
        if scheme in ("http", "https") and url:
            env[scheme + "_proxy"] = url
            env[scheme.upper() + "_PROXY"] = url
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
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)


def run(args, timeout=1800, profile=None):
    """Run one rclone command, terminating it when the laptop suspends."""
    del profile  # retained for compatibility with the original adapter API
    ensure_awake()
    watched = args[0] in ("copy", "check")
    command = [_binary(), *args]
    if watched:
        command += ["--use-json-log", "--stats", "10s", "--stats-log-level", "NOTICE"]
    deadline = time.monotonic() + timeout
    with subprocess.Popen(command, env=_environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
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
