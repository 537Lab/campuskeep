"""跨平台本地数据与课件存储位置管理（支持 Windows 与 macOS 自定义目录与安全迁移）。"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from data_lifecycle import _download_manifest, _hash, _write, guard_database
from platform_compat import atomic_replace_with_retry, default_base_dir, safe_chmod
from settings import expand_user_path

POINTER_FILENAME = "storage-location.json"
WIN_PORTABLE_POINTER = "campuskeep-base-dir.txt"
_STORAGE_STATE_LOCK = threading.Lock()
_PENDING_TARGET = {"dir": None}
_SIZE_CACHE = {"root": None, "ts": 0.0, "bytes": 0}
_SIZE_CACHE_TTL = 30.0
_SIZE_WORKER = None
_SIZE_REQUEST = None


def default_channel_root():
    """返回当前平台与通道的默认固定根目录（用于持久化存储指针，永不随自定义数据目录移动而丢失）。"""
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if local_app:
            return Path(local_app) / "CampusKeep"
        return Path.home() / "AppData" / "Local" / "CampusKeep"
    if sys.platform == "darwin":
        from app_channels import channel_root, configured_channel
        ch = configured_channel() or "stable"
        return channel_root(ch)
    return default_base_dir("CampusKeep")


def pointer_file_path():
    return default_channel_root() / POINTER_FILENAME


def read_saved_custom_base_dir():
    """读取用户通过界面保存的自定义数据根目录（若无或无效返回 None）。"""
    p = pointer_file_path()
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        raw = str(data.get("base_dir") or "").strip()
        if raw:
            return Path(raw).expanduser()
    except Exception:
        return None
    return None


def _scan_dir_size(root: Path, max_files=None):
    """执行目录遍历；后台估算有文件数上限，迁移空间检查则完整遍历。"""
    total = 0
    count = 0
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                count += 1
                if max_files is not None and count > max_files:
                    return total
                try:
                    total += (Path(dirpath) / name).stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _refresh_dir_size():
    """单个守护线程合并刷新请求，锁内只交接状态，绝不在锁内扫盘。"""
    global _SIZE_WORKER, _SIZE_REQUEST
    while True:
        with _STORAGE_STATE_LOCK:
            request = _SIZE_REQUEST
            if request is None:
                _SIZE_WORKER = None
                return
        root, max_files = request
        try:
            total = _scan_dir_size(root, max_files)
        except Exception:
            # 后台估算失败保留历史值，下次请求可重试，不能永久停在计算中。
            total = None
        with _STORAGE_STATE_LOCK:
            # 若存储根目录已经变化，丢弃旧请求结果并处理最新请求。
            if _SIZE_REQUEST is request:
                if total is not None:
                    _SIZE_CACHE.update(root=str(root), ts=time.monotonic(), bytes=total)
                _SIZE_REQUEST = None


def _dir_size_bounded(root: Path, max_files: int = 8000, use_cache: bool = True):
    """立即返回缓存，超过 30 秒由单个后台线程刷新；迁移显式使用同步完整统计。"""
    global _SIZE_WORKER, _SIZE_REQUEST
    root = Path(root)
    if not use_cache:
        return _scan_dir_size(root)
    key = str(root)
    with _STORAGE_STATE_LOCK:
        cached = _SIZE_CACHE["root"] == key
        value = int(_SIZE_CACHE["bytes"]) if cached else 0
        if cached and time.monotonic() - _SIZE_CACHE["ts"] < _SIZE_CACHE_TTL:
            return value
        if _SIZE_REQUEST is None or str(_SIZE_REQUEST[0]) != key:
            _SIZE_REQUEST = (root, max_files)
        if _SIZE_WORKER is None:
            worker = threading.Thread(target=_refresh_dir_size, daemon=True, name="campuskeep-storage-size")
            _SIZE_WORKER = worker
            try:
                worker.start()
            except Exception:
                _SIZE_WORKER = None
                _SIZE_REQUEST = None
                raise
        return value


def _disk_usage_safe(path: Path):
    target = path
    while target and not target.exists():
        parent = target.parent
        if parent == target:
            break
        target = parent
    try:
        u = shutil.disk_usage(str(target))
        return int(u.free), int(u.total)
    except OSError:
        return 0, 0


def _is_windows_c_drive(path: Path) -> bool:
    if sys.platform != "win32":
        return False
    drive = (path.drive or "").upper()
    sys_drive = (os.environ.get("SystemDrive") or "C:").upper()
    return bool(drive) and drive == sys_drive


def storage_snapshot(wb):
    """构建供前端设置页与欢迎向导展示的当前本地存储位置快照。"""
    current_base = Path(wb.root).parent
    default_base = default_channel_root()
    free_b, total_b = _disk_usage_safe(current_base)
    used_b = _dir_size_bounded(Path(wb.root))
    try:
        is_custom = os.path.normcase(os.path.abspath(str(current_base))) != os.path.normcase(os.path.abspath(str(default_base)))
    except Exception:
        is_custom = False
    with _STORAGE_STATE_LOCK:
        pending = _PENDING_TARGET.get("dir")
        calculating = (_SIZE_CACHE["root"] != str(wb.root)
                       or time.monotonic() - _SIZE_CACHE["ts"] >= _SIZE_CACHE_TTL)
    return {
        "current_dir": str(current_base),
        "data_dir": str(wb.root),
        "default_dir": str(default_base),
        "is_custom": is_custom,
        "is_windows_c_drive": _is_windows_c_drive(current_base),
        "disk_free_bytes": free_b,
        "disk_total_bytes": total_b,
        "used_bytes": used_b,
        "used_bytes_calculating": calculating,
        "can_relocate": sys.platform in ("win32", "darwin"),
        "platform": sys.platform,
        "pending_dir": pending,
        "needs_restart": bool(pending),
    }


def _forbidden_system_prefixes():
    """绝对禁止作为存储目录或其父目录的系统/应用敏感路径。"""
    prefixes = []
    if sys.platform == "win32":
        sys_drive = (os.environ.get("SystemDrive") or "C:").rstrip("\\/") + "\\"
        for raw in (
            os.environ.get("WINDIR") or (sys_drive + "Windows"),
            os.environ.get("ProgramFiles") or (sys_drive + "Program Files"),
            os.environ.get("ProgramFiles(x86)") or (sys_drive + "Program Files (x86)"),
            os.environ.get("ProgramData") or (sys_drive + "ProgramData"),
        ):
            if raw:
                prefixes.append(Path(os.path.abspath(raw)))
    else:
        for raw in ("/System", "/Library", "/Applications", "/usr", "/bin", "/sbin", "/etc"):
            prefixes.append(Path(raw))
    return prefixes


def _is_forbidden_system_path(target: Path) -> bool:
    norm_t = os.path.normcase(str(target))
    if sys.platform != "win32" and norm_t in ("/", "/volumes", "/var", "/private/var"):
        return True
    for bad in _forbidden_system_prefixes():
        norm_b = os.path.normcase(str(bad))
        if norm_t == norm_b or norm_t.startswith(norm_b + os.sep):
            return True
    return False


def _has_storage_database(target):
    return any(os.path.lexists(target / "data" / (name + suffix))
               for name in ("history.sqlite3", "workbench.sqlite3")
               for suffix in ("", "-wal", "-shm", "-journal"))


def validate_and_normalize_target(raw_path, current_base: Path):
    """校验并规范化用户选择的新存储目录：先拦截系统敏感路径；若选盘根或已有其他无关文件的目录，自动使用其下 CampusKeep 子目录。"""
    text = str(raw_path or "").strip().strip('"').strip("'")
    if not text:
        raise ValueError("storage_path_empty")
    p = Path(text).expanduser()
    if not p.is_absolute():
        raise ValueError("storage_path_must_be_absolute")
    target = Path(os.path.abspath(str(p)))

    # 先拦截系统目录、应用程序目录及根目录 /、/Volumes（防止追加 CampusKeep 后绕过）
    if _is_forbidden_system_path(target):
        raise ValueError("storage_path_forbidden")

    # 校验盘符/卷已挂载
    anchor = Path(target.anchor) if target.anchor else None
    if anchor is not None and not anchor.exists():
        raise ValueError("storage_drive_not_mounted")
    if sys.platform == "darwin" and len(target.parts) >= 3 and target.parts[1] == "Volumes":
        vol = Path("/") / "Volumes" / target.parts[2]
        if not vol.is_dir():
            raise ValueError("storage_drive_not_mounted")

    # 若用户直接选了盘根（如 D:\ / E:\ / /Volumes/MySSD）或已有其他无关文件的目录，自动落到 <所选>/CampusKeep 子目录
    is_drive_root = (anchor is not None and target == anchor)
    is_vol_root = (sys.platform == "darwin" and len(target.parts) == 3 and target.parts[1] == "Volumes")
    if is_drive_root or is_vol_root:
        target = target / "CampusKeep"
    elif target.exists() and target.is_dir():
        has_ck_marker = (
            (target / "config.json").is_file()
            or (target / "channel.json").is_file()
            or _has_storage_database(target)
        )
        if not has_ck_marker and "campuskeep" not in target.name.lower():
            try:
                non_empty = any(target.iterdir())
            except OSError:
                non_empty = False
            if non_empty:
                target = target / "CampusKeep"

    if _is_forbidden_system_path(target):
        raise ValueError("storage_path_forbidden")
    norm_t = os.path.normcase(str(target))
    if norm_t == os.path.normcase(str(Path.home().resolve())):
        raise ValueError("storage_path_forbidden")

    # 双方均解析真实路径（穿透符号链接/目录联接）后再检查相同与嵌套，防止别名递归复制污染原目录
    cur_real = Path(current_base).resolve()
    try:
        tgt_real = target.resolve()
    except OSError:
        tgt_real = Path(os.path.abspath(str(target)))
    norm_t_real = os.path.normcase(str(tgt_real))
    norm_cur_real = os.path.normcase(str(cur_real))
    if norm_t_real == norm_cur_real:
        raise ValueError("storage_path_unchanged")
    if norm_t_real.startswith(norm_cur_real + os.sep) or norm_cur_real.startswith(norm_t_real + os.sep):
        raise ValueError("storage_path_nested")

    # 拒绝放在当前运行中的应用程序安装目录内部（防止一键更新或升级冲突）
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        norm_exe = os.path.normcase(str(exe_dir))
        if norm_t_real == norm_exe or norm_t_real.startswith(norm_exe + os.sep):
            raise ValueError("storage_path_inside_app")

    return target


def pick_folder_native(initial_dir=None, launch_guard_setter=None):
    """调起系统原生文件夹选择框，返回选中的绝对路径（用户取消返回 None）。"""
    setter = launch_guard_setter or (lambda *_: None)
    if sys.platform == "darwin":
        script = 'POSIX path of (choose folder with prompt "选择 CampusKeep 课件与数据存放文件夹")'
        argv = ["/usr/bin/osascript", "-e", script]
        setter("storage_picker_argv", argv)
        try:
            res = subprocess.run(argv, capture_output=True, text=True, timeout=180, check=False)
            if res.returncode != 0:
                return None
            chosen = (res.stdout or "").strip().rstrip("/")
            return chosen or None
        finally:
            setter("storage_picker_argv", None)

    if sys.platform == "win32":
        from platform_compat import windows_system_exe
        ps_exe = windows_system_exe("powershell.exe")
        init_esc = str(initial_dir or "").replace("'", "''")
        ps_code = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$d.Description = '选择 CampusKeep 课件与数据存放位置（建议选 D 盘、E 盘或外接盘）'; "
            "$d.ShowNewFolderButton = $true; "
            + (f"if (Test-Path -LiteralPath '{init_esc}') {{ $d.SelectedPath = '{init_esc}' }}; " if init_esc else "")
            + "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Write-Output $d.SelectedPath }"
        )
        argv = [ps_exe, "-NoProfile", "-STA", "-Command", ps_code]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        setter("storage_picker_argv", argv)
        try:
            res = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=flags, timeout=180, check=False)
            if res.returncode != 0:
                return None
            chosen = (res.stdout or "").strip()
            return chosen or None
        finally:
            setter("storage_picker_argv", None)

    raise ValueError("storage_picker_unsupported")


def _write_json_safe(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    atomic_replace_with_retry(tmp, path)
    safe_chmod(path, 0o600)


def _copy_sqlite_consistent(src: Path, dst: Path):
    """使用 SQLite 在线备份 API 先写入临时文件再原子替换，避免中途失败损坏已有数据库。"""
    import sqlite3
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_name(f".{dst.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    src_conn = sqlite3.connect(str(src))
    dst_conn = sqlite3.connect(str(tmp_dst))
    try:
        src_conn.backup(dst_conn)
        if dst_conn.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("storage_database_integrity_failed")
    except Exception:
        dst_conn.close()
        src_conn.close()
        try:
            tmp_dst.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    else:
        dst_conn.close()
        src_conn.close()
        atomic_replace_with_retry(tmp_dst, dst)


def _copy_tree_safe(src: Path, dst: Path):
    """安全复制目录树（跳过瞬时锁文件与 tmp 暂存目录，不跟随符号链接，SQLite 使用在线一致性备份）。"""
    skip_names = {".workbench-writer.lock", ".native-application.lock", "tmp", "edge-app-profile", "webview2-data"}
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.name in skip_names or item.is_symlink():
            continue
        if item.name.endswith("-wal") or item.name.endswith("-shm") or item.name.endswith("-journal"):
            continue
        target = dst / item.name
        if item.is_dir():
            _copy_tree_safe(item, target)
        elif item.is_file():
            if item.suffix.lower() == ".sqlite3":
                _copy_sqlite_consistent(item, target)
            else:
                shutil.copy2(str(item), str(target))


def _relocate_downloads(source, target):
    db = target / "data/history.sqlite3"
    if not db.exists():
        return
    # Only rebind versions verified against source metadata and original bytes.
    rows = _download_manifest(source, source / "data")
    with _write(db) as conn:
        guard_database(conn, "history")
        conn.execute("BEGIN IMMEDIATE")
        for row in rows:
            if row["classification"] != "VERIFIED_MAPPING":
                continue
            copied = target / row["relative_path"]
            if copied.stat().st_size != row["bytes"] or _hash(copied) != row["sha256"]:
                raise ValueError("storage_download_hash_mismatch")
            updated = conn.execute(
                "UPDATE downloads SET path=? WHERE scope=? AND id=? AND version=? AND path=? AND hash=?",
                (str(copied), row["scope"], row["id"], row["version"], row["original_path"], row["sha256"]))
            if updated.rowcount != 1:
                raise ValueError("storage_download_identity_conflict")


def relocate_storage(wb, raw_target, migrate_existing=True, write_scope_ctx=None):
    """校验新路径、按需安全迁移已有数据与课件（保留旧目录作备份），并持久化存储位置指针。"""
    current_base = Path(wb.root).parent
    target = validate_and_normalize_target(raw_target, current_base)
    # 迁移模式下拒绝覆盖已包含另一套数据库的非空目标目录（防止误毁已有数据）
    if migrate_existing and _has_storage_database(target):
        raise ValueError("storage_target_has_existing_data")

    used_bytes = _dir_size_bounded(Path(wb.root), use_cache=False) if migrate_existing else 0
    free_bytes, _ = _disk_usage_safe(target)
    if free_bytes and free_bytes < used_bytes + 200 * 1024 * 1024:
        raise ValueError("storage_insufficient_disk_space")

    extra_scopes = [target, pointer_file_path().parent]
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        _wp = Path(sys.executable).resolve().parent / WIN_PORTABLE_POINTER
        if _wp.is_file():
            extra_scopes.append(_wp)
    ctx = write_scope_ctx(*extra_scopes) if callable(write_scope_ctx) else None
    with (ctx if ctx is not None else _null_ctx()):
        # 验证目标可创建并真实可写
        try:
            target.mkdir(parents=True, exist_ok=True)
            if sys.platform != "win32":
                try:
                    os.chmod(target, 0o700)
                except OSError:
                    pass
            probe = target / f".campuskeep-write-probe-{uuid.uuid4().hex[:8]}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError:
            raise ValueError("storage_target_not_writable") from None

        if migrate_existing:
            with wb.lock:
                for sub in ("data", "recordings", "credentials", "preferences"):
                    src_sub = current_base / sub
                    if src_sub.is_dir():
                        _copy_tree_safe(src_sub, target / sub)
                _relocate_downloads(current_base, target)
                for fn in ("channel.json", "ui_preferences.json", "reminder_policy.json"):
                    src_f = current_base / fn
                    if src_f.is_file():
                        shutil.copy2(str(src_f), str(target / fn))
                        safe_chmod(target / fn, 0o600)
                # 只重定位随应用迁移的录音目录，保留用户选择的外部目录。
                src_cfg = current_base / "config.json"
                if src_cfg.is_file():
                    cfg = json.loads(src_cfg.read_text(encoding="utf-8"))
                    cfg["data_root"] = str(target / "data")
                    recordings = cfg.get("recordings_root")
                    if not recordings or expand_user_path(recordings).resolve() == (current_base / "recordings").resolve():
                        cfg["recordings_root"] = str(target / "recordings")
                    _write_json_safe(target / "config.json", cfg)
            # 确认目录骨架完整
            for sub in ("data", "logs", "tmp", "preferences", "recordings"):
                (target / sub).mkdir(parents=True, exist_ok=True)
                if sys.platform != "win32":
                    try:
                        os.chmod(target / sub, 0o700)
                    except OSError:
                        pass

        # Windows 若安装目录已存在便携指针 campuskeep-base-dir.txt，则同步更新或清除避免旧配置残留
        win_ptr_remains = False
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            win_ptr = Path(sys.executable).resolve().parent / WIN_PORTABLE_POINTER
            if win_ptr.is_file():
                try:
                    if os.path.normcase(str(target)) == os.path.normcase(str(default_channel_root())):
                        win_ptr.unlink()
                    else:
                        win_ptr.write_text(str(target) + "\n", encoding="utf-8")
                except OSError:
                    win_ptr_remains = True

        # 写入持久化指针（全局默认通道目录）
        default_base = default_channel_root()
        is_reset_default = os.path.normcase(str(target)) == os.path.normcase(str(default_base))
        ptr_file = pointer_file_path()
        if is_reset_default and not win_ptr_remains:
            try:
                ptr_file.unlink(missing_ok=True)
            except OSError:
                pass
        else:
            _write_json_safe(ptr_file, {"version": 1, "base_dir": str(target), "updated_at": int(time.time())})

    with _STORAGE_STATE_LOCK:
        _PENDING_TARGET["dir"] = str(target)
        _SIZE_CACHE["root"] = None

    return {
        "ok": True,
        "target_dir": str(target),
        "migrated": bool(migrate_existing),
        "needs_restart": True,
        "storage": storage_snapshot(wb),
    }


def schedule_restart_for_storage(wb, launch_guard_setter=None):
    """启动新实例并安排当前进程 1 秒后优雅退出，使新存储位置立即生效。"""
    setter = launch_guard_setter or (lambda *_: None)
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        ps_exe = None
        try:
            from platform_compat import windows_system_exe
            ps_exe = windows_system_exe("powershell.exe")
        except Exception:
            pass
        if ps_exe:
            exe_q = exe.replace("'", "''")
            cwd_q = str(Path(exe).parent).replace("'", "''")
            ps_code = f"Remove-Item Env:CAMPUSKEEP_BASE_DIR -ErrorAction SilentlyContinue; Remove-Item Env:CAMPUSKEEP_CONFIG -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 1600; Start-Process -FilePath '{exe_q}' -WorkingDirectory '{cwd_q}'"
            argv = [ps_exe, "-NonInteractive", "-InputFormat", "None", "-NoProfile", "-Command", ps_code]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            clean_env = os.environ.copy()
            clean_env.pop("CAMPUSKEEP_BASE_DIR", None)
            clean_env.pop("CAMPUSKEEP_CONFIG", None)
            setter("storage_restart_argv", argv)
            try:
                subprocess.Popen(argv, env=clean_env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
            finally:
                setter("storage_restart_argv", None)
            def _exit_win():
                time.sleep(0.8)
                try: wb.closed = True
                except Exception: pass
                os._exit(0)
            threading.Thread(target=_exit_win, daemon=True).start()
            return {"ok": True, "restarting": True}

    if sys.platform == "darwin":
        from app_updater import detect_install_target
        tgt = detect_install_target()
        app_path = tgt.get("path")
        if app_path:
            sh_cmd = f"sleep 1.2; /usr/bin/open -n {shlex_quote(app_path)}"
            argv = ["/bin/sh", "-c", sh_cmd]
            setter("storage_restart_argv", argv)
            try:
                subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
            finally:
                setter("storage_restart_argv", None)
            def _exit_mac():
                time.sleep(0.6)
                try:
                    import signal
                    os.kill(os.getppid(), signal.SIGTERM)
                except Exception:
                    os._exit(0)
            threading.Thread(target=_exit_mac, daemon=True).start()
            return {"ok": True, "restarting": True}

    return {"ok": True, "restarting": False, "message": "请手动重启 CampusKeep 以使用新存储位置。"}


def shlex_quote(s: str) -> str:
    import shlex
    return shlex.quote(str(s))


class _null_ctx:
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
