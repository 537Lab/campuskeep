"""Explicit local data backup and integrity report; never deletes source data."""
import argparse
import datetime as dt
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

from settings import config_path, data_root, load_config
from platform_compat import safe_chmod
from data_lifecycle import _clean


def _sqlite_ro_uri(path):
    """使用标准 URI 百分号编码构造 SQLite 只读 URI，兼容含 # 或 ? 的目录名。"""
    return Path(path).resolve().as_uri() + "?mode=ro"


def database_check(path):
    connection = sqlite3.connect(_sqlite_ro_uri(path), uri=True)
    try:
        return connection.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        connection.close()


def snapshot_database(source, target):
    read = sqlite3.connect(_sqlite_ro_uri(source), uri=True)
    write = sqlite3.connect(str(target))
    try:
        read.backup(write)
        write.commit()
    finally:
        write.close()
        read.close()
    if database_check(target) != "ok":
        raise RuntimeError("backup_database_integrity_failed")


def sizes(root):
    categories = {}
    for name in ("raw", "courses", "assistant_shared", "school_mail", "classroom_packets"):
        folder = root / name
        categories[name] = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file()) if folder.exists() else 0
    return categories


def create(destination, include_files=False, include_recordings=False):
    root = data_root().resolve()
    if not root.is_dir():
        raise FileNotFoundError("data_root_missing")
    destination = Path(destination).expanduser().resolve()
    if destination == root or root in destination.parents:
        raise ValueError("backup_destination_must_be_outside_data_root")
    recordings = Path(load_config()["recordings_root"]).expanduser().resolve()
    if include_recordings and (destination == recordings or recordings in destination.parents):
        raise ValueError("backup_destination_must_be_outside_recordings_root")
    destination.mkdir(parents=True, exist_ok=True)
    safe_chmod(destination, 0o700)
    stamp = dt.datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    final = destination / ("snapshot-" + stamp)
    if final.exists():
        raise FileExistsError("backup_name_collision")
    with tempfile.TemporaryDirectory(prefix="snapshot-staging-", dir=destination) as scratch:
        staging = Path(scratch) / final.name
        staging.mkdir(mode=0o700)
        checks = {}
        for name in ("history.sqlite3", "workbench.sqlite3"):
            source = root / name
            if source.is_symlink():
                raise ValueError("backup_symlink_file")
            if source.is_file():
                checks[name] = database_check(source)
                if checks[name] != "ok":
                    raise RuntimeError("source_database_integrity_failed:" + name)
                snapshot_database(source, staging / name)
        config = config_path()
        if config.is_file():
            (staging / "config.json").write_text(
                json.dumps(_clean(json.loads(config.read_text(encoding="utf-8"))),
                           ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            safe_chmod(staging / "config.json", 0o600)
        for name in ("STATUS.txt", "LAST_COMPLETED_RUN.json", "SOURCE_GENERATION.json"):
            source = root / name
            if source.is_symlink():
                raise ValueError("backup_symlink_file")
            if source.is_file():
                shutil.copy2(source, staging / name)
        copied = []
        if include_files:
            for name in ("raw", "courses", "assistant_shared", "classroom_packets", "school_mail"):
                source = root / name
                if source.is_dir():
                    if source.is_symlink() or any(p.is_symlink() for p in source.rglob("*")):
                        raise ValueError("backup_symlink_file")
                    shutil.copytree(source, staging / name, symlinks=False)
                    copied.append(name)
        if include_recordings and recordings.is_dir():
            if any(p.is_symlink() for p in recordings.rglob("*")):
                raise ValueError("backup_symlink_file")
            shutil.copytree(recordings, staging / "recordings", symlinks=False)
            copied.append("recordings")
        manifest = {"created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "database_integrity": checks, "source_data_root": str(root),
                    "source_sizes_bytes": sizes(root), "copied_file_categories": copied,
                    "note": "A database-only snapshot does not protect downloaded files. Use --include-files and --include-recordings to copy them to an external destination."}
        (staging / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staging.rename(final)
    return final


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--destination", required=True)
    parser.add_argument("--include-files", action="store_true")
    parser.add_argument("--include-recordings", action="store_true")
    args = parser.parse_args()
    print(create(args.destination, args.include_files, args.include_recordings))
