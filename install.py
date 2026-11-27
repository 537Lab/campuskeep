#!/usr/bin/env python3
"""Install source locally without migrating or touching another study system."""
import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))
from settings import CONFIG_ENV, IDENTIFIER_PREFIX, user_home

LAUNCHD_PREFIX = IDENTIFIER_PREFIX
LEGACY_WRITER_LABELS = (
    "hk.cityu.study-sync",
    "hk.cityu.study-workbench",
    "org.canvas-study-library.sync",
    "org.canvas-study-library.web",
    "org.canvas-study-library.mail",
)


def legacy_writer_labels(agents):
    """Return known legacy writer labels whose launch-agent files still exist."""
    agents = Path(agents)
    return [label for label in LEGACY_WRITER_LABELS if (agents / (label + ".plist")).is_file()]


def preflight_legacy_writers(agents):
    """Refuse a new scheduled install when known old writers remain installed."""
    present = legacy_writer_labels(agents)
    if present:
        raise RuntimeError(
            "legacy_writer_agents_present: " + ", ".join(present)
            + "; refusing to register CampusKeep jobs. Review and migrate these "
            "writers before attempting a scheduled install."
        )


def valid_canvas_origin(value):
    parts = urlsplit(value)
    try:
        port_valid = parts.port is None or 1 <= parts.port <= 65535
    except ValueError:
        port_valid = False
    return (parts.scheme == "https" and bool(parts.hostname) and port_valid
            and parts.path in ("", "/")
            and not any((parts.username, parts.password, parts.query, parts.fragment)))


def install(base, canvas_url, register_jobs=True):
    if register_jobs and sys.platform != "darwin":
        raise RuntimeError("automatic launchd installation requires macOS")
    agents = user_home() / "Library" / "LaunchAgents"
    if register_jobs:
        preflight_legacy_writers(agents)
    base = Path(base).expanduser().resolve()
    config_path = base / "config.json"
    app = base / "app"
    data = base / "data"
    base.mkdir(parents=True, exist_ok=True)
    os.chmod(base, 0o700)
    data.mkdir(exist_ok=True)
    os.chmod(data, 0o700)
    if not config_path.exists():
        if not canvas_url or not valid_canvas_origin(canvas_url):
            raise ValueError("first install requires --canvas-url https://your-canvas.example.edu")
        config = json.loads((HERE / "config.example.json").read_text(encoding="utf-8"))
        config["canvas_url"] = canvas_url.rstrip("/")
        config["data_root"] = str(data)
        config["recordings_root"] = str(user_home() / "Documents" / "Class Recordings")
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(config_path, 0o600)
    if not (base / "translation_config.json").exists():
        shutil.copy2(HERE / "translation_config.example.json", base / "translation_config.json")
        os.chmod(base / "translation_config.json", 0o600)

    with tempfile.TemporaryDirectory(prefix="campuskeep-install-", dir=base) as temporary:
        staged = Path(temporary) / "app"
        shutil.copytree(HERE / "src", staged,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
        # Bundle only public module guides; never migration evidence or user config.
        from src.module_registry import DOCUMENTS
        for relative in DOCUMENTS.values():
            destination = staged / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(HERE / relative, destination)
        cli_dir = staged / "bin"
        cli_dir.mkdir()
        cli_path = cli_dir / "campuskeep"
        shutil.copy2(HERE / "campuskeep", cli_path)
        os.chmod(cli_path, 0o755)
        backup = None
        if app.exists():
            backup_dir = base / "backups"
            backup_dir.mkdir(exist_ok=True)
            backup = backup_dir / ("app-" + __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M%S"))
            if backup.exists():
                raise FileExistsError("backup_name_collision")
            app.rename(backup)
        try:
            staged.rename(app)
        except Exception:
            if backup is not None and not app.exists():
                backup.rename(app)
            raise

    labels = []
    if register_jobs:
        agents.mkdir(parents=True, exist_ok=True)
        env = {CONFIG_ENV: str(config_path), "PYTHONUNBUFFERED": "1"}
        jobs = [
            (LAUNCHD_PREFIX + ".sync",
             {"ProgramArguments": [sys.executable, str(app / "sync.py"), "--scheduled"],
              "RunAtLoad": True, "StartInterval": 60}),
            (LAUNCHD_PREFIX + ".web",
             {"ProgramArguments": [sys.executable, str(app / "workbench_server.py")],
              "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 15}),
        ]
        config = json.loads(config_path.read_text(encoding="utf-8"))
        if config.get("mail", {}).get("enabled"):
            jobs.append((LAUNCHD_PREFIX + ".mail",
                         {"ProgramArguments": [sys.executable, str(app / "mail_poll.py")],
                          "RunAtLoad": True, "StartInterval": 900}))
        domain = "gui/" + str(os.getuid())
        for label, fields in jobs:
            plist = agents / (label + ".plist")
            payload = dict(fields, Label=label, WorkingDirectory=str(app),
                           EnvironmentVariables=env,
                           StandardOutPath=str(data / (label + ".stdout.log")),
                           StandardErrorPath=str(data / (label + ".stderr.log")))
            plist.write_bytes(plistlib.dumps(payload))
            subprocess.run(["/bin/launchctl", "bootout", domain + "/" + label], capture_output=True)
            result = subprocess.run(["/bin/launchctl", "bootstrap", domain, str(plist)], capture_output=True)
            if result.returncode:
                raise RuntimeError("launchd_bootstrap_failed:" + label)
            labels.append(label)
    return {"app": str(app), "config": str(config_path), "data": str(data),
            "launchd": labels, "web": "http://127.0.0.1:18474/"}


def main():
    parser = argparse.ArgumentParser(description="Install CampusKeep source on this Mac")
    parser.add_argument("--canvas-url", help="Your institution's HTTPS Canvas root URL")
    parser.add_argument("--base", default=str(user_home() / "Library" / "Application Support" / "CampusKeep"))
    parser.add_argument("--no-launchd", action="store_true", help="Copy files only; useful for tests or manual use")
    args = parser.parse_args()
    try:
        print(json.dumps(install(args.base, args.canvas_url, not args.no_launchd), ensure_ascii=False, indent=2))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
