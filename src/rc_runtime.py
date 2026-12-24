"""Fail-closed, offline desktop profile; reuse the existing Store and Workbench."""
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import quote as _uri_quote
import stat
import sys
import tempfile
try:
    import fcntl
except ImportError:
    fcntl = None
import threading
import time
import subprocess
from contextlib import contextmanager

# A dispatch capability exists only while a Catalog-verified descriptor is held.
_launch = threading.local()
_network = threading.local()
_legacy_read = threading.local()
_cloud_write = threading.local()
_storage_write = threading.local()
DEMO = False


def _safe_cloud_folder(folder_value):
    """校验用户显式配置的本地云盘镜像目录，拒绝系统目录、敏感子树、应用私有目录或用户家目录根路径。"""
    if not isinstance(folder_value, str) or not folder_value.strip():
        raise ValueError("cloud_folder_unavailable")
    raw = Path(folder_value.strip()).expanduser()
    if raw.is_symlink():
        raise ValueError("cloud_folder_unavailable")
    resolved = raw.resolve()
    home = Path.home().resolve()
    exact_forbidden = {
        Path("/").resolve(),
        home,
        Path("/Users"),
        Path("/var"),
        Path("/private/var"),
        Path("/tmp"),
        Path("/private/tmp"),
    }
    subtree_forbidden = [
        Path("/System"),
        Path("/Library"),
        Path("/Applications"),
        Path("/usr"),
        Path("/bin"),
        Path("/sbin"),
        Path("/etc"),
        Path("/private/etc"),
        Path("/var/db"),
        Path("/var/root"),
        Path("/var/run"),
        Path("/var/log"),
        Path("/private/var/db"),
        Path("/private/var/root"),
        Path("/private/var/run"),
        Path("/private/var/log"),
        home / ".ssh",
        home / ".gnupg",
        home / ".aws",
        home / "Library" / "LaunchAgents",
        home / "Library" / "Keychains",
    ]
    try:
        import settings as _settings
        subtree_forbidden.append(Path(_settings.base_dir()).expanduser().resolve())
    except Exception:
        pass
    if (resolved in exact_forbidden or len(resolved.parts) < 3
            or any(resolved == f or resolved.is_relative_to(f) for f in subtree_forbidden)):
        raise ValueError("cloud_folder_unavailable")
    # 目标目录不存在时，仅当其直接父目录已存在且安全才允许后续自动创建该末级子目录
    if not resolved.exists() and not resolved.parent.is_dir():
        raise ValueError("cloud_folder_unavailable")
    if resolved.exists() and not resolved.is_dir():
        raise ValueError("cloud_folder_unavailable")
    return resolved


def _cloud_write_allowed(target_path):
    allowed = getattr(_cloud_write, "root", None)
    if allowed is None:
        return False
    try:
        return Path(target_path).resolve().is_relative_to(allowed)
    except OSError:
        return False


def _storage_write_allowed(target_path):
    roots = getattr(_storage_write, "roots", None)
    if not roots:
        return False
    try:
        resolved = Path(target_path).resolve()
        return any(resolved == r or resolved.is_relative_to(r) for r in roots)
    except OSError:
        return False


@contextmanager
def allow_storage_write(*roots):
    """线程级受控写白名单：仅在用户显式更改数据存储位置时，放行新目标目录与指针目录写入。"""
    resolved = []
    for item in roots:
        if item is None:
            continue
        try:
            resolved.append(Path(item).resolve())
        except OSError:
            resolved.append(Path(os.path.abspath(str(item))))
    prev = getattr(_storage_write, "roots", None)
    _storage_write.roots = tuple(resolved)
    try:
        yield
    finally:
        _storage_write.roots = prev


def _set_launch_guard(attr, value):
    setattr(_launch, attr, value)


def detect_cloud_folders():
    """纯只读探测本机常见云盘挂载目录（Google Drive / OneDrive / iCloud / Dropbox），返回可一键启用的安全目标路径。"""
    home = Path.home()
    raw_candidates = []  # (provider, base_label, mount_root)

    if sys.platform == "darwin":
        cloud_storage = home / "Library" / "CloudStorage"
        try:
            if cloud_storage.is_dir():
                for entry in sorted(cloud_storage.iterdir(), key=lambda p: p.name.lower()):
                    if not entry.is_dir() or entry.is_symlink():
                        continue
                    lower = entry.name.lower()
                    if lower.startswith("googledrive"):
                        picked = None
                        for sub_name in ("My Drive", "我的云端硬盘", "我的雲端硬碟"):
                            sub = entry / sub_name
                            if sub.is_dir() and not sub.is_symlink():
                                picked = sub
                                break
                        raw_candidates.append(("google_drive", "Google Drive（支持 ChatGPT / Gemini / NotebookLM）", picked or entry))
                    elif lower.startswith("onedrive"):
                        raw_candidates.append(("onedrive", "OneDrive（支持 ChatGPT）", entry))
                    elif lower.startswith("dropbox"):
                        raw_candidates.append(("dropbox", "Dropbox（支持 ChatGPT）", entry))
        except OSError:
            pass
    elif sys.platform == "win32":
        for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
            drive_root = Path(f"{letter}:\\")
            try:
                if not drive_root.exists():
                    continue
                for sub_name in ("My Drive", "我的云端硬盘", "我的雲端硬碟"):
                    sub = drive_root / sub_name
                    if sub.is_dir():
                        raw_candidates.append(("google_drive", f"Google Drive ({letter}:)", sub))
                        break
            except OSError:
                continue
        for env_key in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
            val = os.environ.get(env_key)
            if val:
                p = Path(val)
                if p.is_dir():
                    raw_candidates.append(("onedrive", "OneDrive", p))

    # 通用兜底目录（macOS / Windows / Linux 均适用）
    for folder_name, provider, label in (
        ("Google Drive", "google_drive", "Google Drive"),
        ("OneDrive", "onedrive", "OneDrive"),
        ("Dropbox", "dropbox", "Dropbox"),
    ):
        cand = home / folder_name
        try:
            if cand.is_dir() and not cand.is_symlink():
                raw_candidates.append((provider, label, cand))
        except OSError:
            pass

    results = []
    seen = set()
    label_counts = {}
    for provider, base_label, mount_root in raw_candidates:
        target = mount_root / "CampusKeep"
        try:
            safe_target = _safe_cloud_folder(str(target))
        except (ValueError, OSError):
            continue
        key = str(safe_target)
        if key in seen:
            continue
        seen.add(key)
        count = label_counts.get(base_label, 0) + 1
        label_counts[base_label] = count
        display_label = base_label if count == 1 else f"{base_label} #{count}"
        results.append({
            "provider": provider,
            "label": display_label,
            "folder": key,
            "exists": safe_target.is_dir(),
        })
    return results


_RCLONE_PROVIDER_CACHE = {}


def detect_active_cloud_provider(cfg, private_root=None):
    """只读识别当前启用的云盘厂商（绝不读取或暴露任何凭据 token）。"""
    ctype = (cfg or {}).get("type")
    explicit = str((cfg or {}).get("provider") or "").strip().lower()
    if ctype in ("folder", "rclone") and explicit in ("google_drive", "onedrive", "dropbox", "box"):
        return explicit
    if ctype == "folder":
        fp = str(cfg.get("folder") or "").lower()
        if "googledrive" in fp or "google drive" in fp:
            return "google_drive"
        if "onedrive" in fp:
            return "onedrive"
        if "dropbox" in fp:
            return "dropbox"
        if "box" in fp:
            return "box"
        return ""
    if ctype != "rclone":
        return ""
    remote_full = str(cfg.get("remote") or "").strip()
    remote_name = remote_full.split(":", 1)[0].strip() if ":" in remote_full else ""
    if not remote_name:
        return ""
    type_map = {"drive": "google_drive", "onedrive": "onedrive", "dropbox": "dropbox", "box": "box"}
    candidates = []
    try:
        from settings import user_home
        home = user_home()
    except Exception:
        home = Path.home()
    allowed_conf_roots = [(home / ".config" / "rclone").resolve()]
    if private_root is not None:
        allowed_conf_roots.append(Path(private_root).resolve())
    if cfg.get("rclone_config"):
        try:
            custom_conf = Path(str(cfg["rclone_config"])).expanduser().resolve()
            blocked_conf_roots = (
                Path("/etc"), Path("/private/etc"), Path("/System"), Path("/Library"),
                home / ".ssh", home / ".gnupg", home / ".aws",
            )
            in_allowed = any(custom_conf.is_relative_to(r) for r in allowed_conf_roots)
            is_named_rclone_conf = (
                custom_conf.name == "rclone.conf"
                and not any(custom_conf.is_relative_to(b) for b in blocked_conf_roots)
            )
            if in_allowed or is_named_rclone_conf:
                candidates.append(custom_conf)
        except OSError:
            pass
    if private_root is not None:
        candidates.append(Path(private_root) / "rclone.conf")
        candidates.append(Path(private_root) / "private" / "rclone.conf")
    candidates.append(home / ".config" / "rclone" / "rclone.conf")
    section_header = f"[{remote_name}]"
    for conf_path in candidates:
        try:
            if not conf_path.is_file():
                continue
            in_sec = False
            for raw_line in conf_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw_line.strip()
                if not line or line.startswith(("#", ";")):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    in_sec = (line == section_header)
                    continue
                if in_sec and line.lower().startswith("type") and "=" in line:
                    k, v = line.split("=", 1)
                    if k.strip().lower() == "type":
                        mapped = type_map.get(v.strip().lower())
                        if mapped:
                            return mapped
        except OSError:
            continue
    low = remote_full.lower()
    for hint, pid in (("gdrive", "google_drive"), ("drive", "google_drive"), ("onedrive", "onedrive"), ("dropbox", "dropbox"), ("box", "box")):
        if hint in low:
            return pid
    return ""


@contextmanager
def legacy_source_read(root):
    """Admit only recognized old stores for an explicit, read-only preview.

    This capability cannot admit a writable SQLite URI or another file in an
    old application's directory, and is removed before applying target changes.
    """
    from legacy_import import allowed_source_paths
    root=Path(root).absolute()
    if root not in allowed_source_paths() or root.resolve() != root:
        raise PermissionError('legacy_unrecognized_source')
    paths={root/'workbench.sqlite3',root/'history.sqlite3',root/'assistant_shared/STUDY_INDEX.json'}
    previous=getattr(_legacy_read,'paths',set())
    _legacy_read.paths=paths
    try:
        yield
    finally:
        _legacy_read.paths=previous


def legacy_read_allowed(path, database=None):
    path=Path(path).absolute()
    if path not in getattr(_legacy_read,'paths',set()) or path.resolve() != path:
        return False
    if database is not None:
        from urllib.parse import urlsplit, parse_qs
        if not database.startswith('file:') or parse_qs(urlsplit(database).query) != {'mode':['ro']}:
            return False
    return True

@contextmanager
def manual_network():
    """Thread-scoped exception for an explicitly requested C1-L desktop GET."""
    _network.enabled = True
    try:
        yield
    finally:
        _network.enabled = False

def check_launch(executable, argv):
    capability = getattr(_launch, "capability", None)
    if getattr(_launch, "cloud_rclone_bin", None):
        allowed_bin = str(Path(_launch.cloud_rclone_bin).resolve())
        if executable and str(Path(executable).resolve()) == allowed_bin and isinstance(argv, (list, tuple)) and len(argv) >= 2 and str(Path(argv[0]).resolve()) == allowed_bin:
            if any(isinstance(a, str) and (a == "--password-command" or a.startswith("--password-command=") or a == "--rc" or a.startswith("--rc-")) for a in argv[1:]):
                raise PermissionError("rc_process_disabled")
            idx = 1
            while idx + 1 < len(argv) and argv[idx] in ("--config",):
                idx += 2
            subcmd = argv[idx] if idx < len(argv) else ""
            if subcmd in ("lsf", "copy", "check", "copyto", "mkdir", "listremotes", "version", "about"):
                return
            if subcmd == "config" and idx + 1 < len(argv) and argv[idx + 1] == "create":
                return
    if getattr(_launch, "updater_codesign_target", None):
        expected_target = str(Path(_launch.updater_codesign_target).resolve())
        if executable == "/usr/bin/codesign" and tuple(argv) == ("/usr/bin/codesign", "--verify", "--deep", "--strict", str(_launch.updater_codesign_target)):
            import settings
            tmp_root = (Path(settings.base_dir()) / "tmp").resolve()
            if Path(expected_target).is_relative_to(tmp_root):
                return
    if getattr(_launch, "updater_helper_script", None):
        expected_script = Path(_launch.updater_helper_script).resolve()
        import settings
        tmp_roots = [(Path(settings.base_dir()) / "tmp").resolve()]
        cfg_env = (os.environ.get("CAMPUSKEEP_CONFIG") or "").strip()
        if cfg_env:
            tmp_roots.append((Path(cfg_env).resolve().parent / "tmp").resolve())
        if any(expected_script.is_relative_to(r) for r in tmp_roots) and expected_script.is_file():
            if executable == "/bin/sh" and tuple(argv) == ("/bin/sh", str(_launch.updater_helper_script)):
                return
            if sys.platform == "win32":
                from platform_compat import windows_system_exe
                ps_exe = windows_system_exe("powershell.exe")
                allowed_ps_argvs = {
                    (ps_exe, "-NonInteractive", "-InputFormat", "None", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_launch.updater_helper_script)),
                    (ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_launch.updater_helper_script)),
                }
                if (str(executable or "").lower() == ps_exe.lower()
                        and expected_script.suffix.lower() == ".ps1"
                        and tuple(argv) in allowed_ps_argvs):
                    return
    if getattr(_launch, "osascript_notify_argv", None):
        expected_argv = tuple(_launch.osascript_notify_argv)
        if executable == "/usr/bin/osascript" and tuple(argv) == expected_argv and len(expected_argv) == 3 and expected_argv[1] == "-e" and str(expected_argv[2]).startswith("display notification "):
            return
        if sys.platform == "win32":
            from platform_compat import windows_system_exe
            ps_exe = windows_system_exe("powershell.exe")
            if (str(executable or "").lower() == ps_exe.lower()
                    and tuple(argv) == expected_argv
                    and len(expected_argv) == 4
                    and str(expected_argv[0]).lower() == ps_exe.lower()
                    and expected_argv[1] == "-NoProfile"
                    and expected_argv[2] == "-Command"
                    and "ToastNotificationManager" in str(expected_argv[3])):
                return
    if getattr(_launch, "storage_picker_argv", None):
        expected_picker = tuple(_launch.storage_picker_argv)
        if (executable == "/usr/bin/osascript"
                and tuple(argv) == expected_picker
                and len(expected_picker) == 3
                and expected_picker[1] == "-e"
                and str(expected_picker[2]).startswith("POSIX path of (choose folder ")):
            return
        if sys.platform == "win32":
            from platform_compat import windows_system_exe
            ps_exe = windows_system_exe("powershell.exe")
            if (str(executable or "").lower() == ps_exe.lower()
                    and tuple(argv) == expected_picker
                    and len(expected_picker) == 5
                    and str(expected_picker[0]).lower() == ps_exe.lower()
                    and expected_picker[1:4] == ("-NoProfile", "-STA", "-Command")
                    and "FolderBrowserDialog" in str(expected_picker[4])):
                return
    if getattr(_launch, "storage_restart_argv", None):
        expected_restart = tuple(_launch.storage_restart_argv)
        if (executable == "/bin/sh"
                and tuple(argv) == expected_restart
                and len(expected_restart) == 3
                and expected_restart[1] == "-c"
                and str(expected_restart[2]).startswith("sleep 1.2; /usr/bin/open -n ")):
            return
        if sys.platform == "win32":
            from platform_compat import windows_system_exe
            ps_exe = windows_system_exe("powershell.exe")
            if (str(executable or "").lower() == ps_exe.lower()
                    and tuple(argv) == expected_restart
                    and len(expected_restart) == 7
                    and str(expected_restart[0]).lower() == ps_exe.lower()
                    and expected_restart[1:6] == ("-NonInteractive", "-InputFormat", "None", "-NoProfile", "-Command")
                    and "Start-Sleep -Milliseconds 1600; Start-Process -FilePath " in str(expected_restart[6])):
                return
    if sys.platform == "win32" and getattr(_launch, "win_native_argv", None):
        from platform_compat import windows_system_exe
        expected_win = tuple(_launch.win_native_argv)
        allowed_exes = {windows_system_exe("explorer.exe").lower(), windows_system_exe("notepad.exe").lower()}
        if (str(executable or "").lower() in allowed_exes
                and tuple(argv) == expected_win
                and expected_win
                and str(expected_win[0]).lower() == str(executable or "").lower()):
            return
    if not capability or executable != "/usr/bin/open" or tuple(argv) != capability[0]:
        raise PermissionError("rc_process_disabled")
    verified = capability[1]
    if getattr(_launch, "archive_mode", False):
        target = Path(verified).resolve()
        import settings
        exports_root = (Path(settings.base_dir()) / "exports").resolve()
        if target.parent != exports_root or target.is_symlink() or not target.is_dir():
            raise PermissionError("rc_file_open_disabled")
        return
    if getattr(_launch, "calendar_export_mode", False):
        target = Path(verified).resolve()
        import settings
        exports_root = (Path(settings.base_dir()) / "exports").resolve()
        if target.parent != exports_root or target.suffix.lower() != ".ics" or target.is_symlink() or not target.is_file():
            raise PermissionError("rc_file_open_disabled")
        return
    if getattr(_launch, "courses_root_mode", False):
        target = Path(verified).resolve()
        import settings
        courses_root = (Path(settings.base_dir()) / "data" / "courses").resolve()
        if target != courses_root or target.is_symlink() or not target.is_dir():
            raise PermissionError("rc_file_open_disabled")
        return
    from local_files import anchored_stream
    if not verified.unchanged():
        raise PermissionError("rc_file_open_disabled")
    with anchored_stream(verified.path) as current:
        info = os.fstat(current.fileno())
        if verified.signature != tuple(getattr(info, k) for k in ("st_dev", "st_ino", "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")):
            raise PermissionError("rc_file_open_disabled")

def dispatch_courses_folder(root):
    """安全打开本机 data/courses 课程文件根目录（Finder / 资源管理器）。"""
    from platform_compat import is_reparse_or_symlink, open_path_native, verify_safe_tree_windows
    courses_dir = Path(root) / "courses"
    courses_dir.mkdir(parents=True, exist_ok=True)
    resolved = courses_dir.resolve()
    expected = (Path(root).resolve() / "courses").resolve()
    if resolved != expected or is_reparse_or_symlink(courses_dir) or not resolved.is_dir():
        raise ValueError("local_file_open_failed")
    if sys.platform == "win32":
        verify_safe_tree_windows(resolved)
        if not open_path_native(resolved, reveal=False):
            raise ValueError("local_file_open_failed")
        return {"ok": True, "status": "OPEN_REQUESTED", "path": str(resolved)}
    argv = ["/usr/bin/open", str(resolved)]
    _launch.capability = (tuple(argv), resolved)
    _launch.courses_root_mode = True
    try:
        check_launch(argv[0], argv)
        result = subprocess.run(argv, timeout=10, check=False, capture_output=True)
        if result.returncode:
            raise ValueError("local_file_open_failed")
        return {"ok": True, "status": "OPEN_REQUESTED", "path": str(resolved)}
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("local_file_open_failed") from None
    finally:
        _launch.capability = None
        _launch.courses_root_mode = False


def dispatch_archive_reveal(target):
    """仅允许揭示 private/exports 目录内已验证存在的学期档案文件夹。"""
    import settings
    from platform_compat import is_reparse_or_symlink, open_path_native, verify_safe_tree_windows
    exports_root = (Path(settings.base_dir()) / "exports").resolve()
    resolved = Path(target).resolve()
    if resolved.parent != exports_root or is_reparse_or_symlink(resolved) or not resolved.is_dir():
        raise ValueError("archive_path_unavailable")
    if sys.platform == "win32":
        from platform_compat import windows_system_exe
        verify_safe_tree_windows(resolved)
        _launch.win_native_argv = (windows_system_exe("explorer.exe"), "/select," + str(resolved))
        try:
            if not open_path_native(resolved, reveal=True):
                raise ValueError("archive_reveal_failed")
        finally:
            _launch.win_native_argv = None
        return {"ok": True, "status": "OPEN_REQUESTED"}
    argv = ["/usr/bin/open", "-R", str(resolved)]
    _launch.capability = (tuple(argv), resolved)
    _launch.archive_mode = True
    try:
        check_launch(argv[0], argv)
        result = subprocess.run(argv, timeout=10, check=False, capture_output=True)
        if result.returncode:
            raise ValueError("archive_reveal_failed")
        return {"ok": True, "status": "OPEN_REQUESTED"}
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("archive_reveal_failed") from None
    finally:
        _launch.capability = None
        _launch.archive_mode = False


@contextmanager
def allow_os_notification(argv):
    """线程局部放行受限的 macOS 原生通知 osascript 调用。"""
    prev = getattr(_launch, "osascript_notify_argv", None)
    _launch.osascript_notify_argv = tuple(argv)
    try:
        yield
    finally:
        _launch.osascript_notify_argv = prev


def dispatch_calendar_reveal(target, open_app=False):
    """仅允许揭示或用系统日历打开 exports 目录内刚导出的 .ics 日历文件。"""
    from platform_compat import is_reparse_or_symlink, open_path_native, verify_safe_tree_windows
    resolved = Path(target).resolve()
    if resolved.suffix.lower() != ".ics" or is_reparse_or_symlink(resolved) or not resolved.is_file():
        return False
    if sys.platform == "win32":
        from platform_compat import windows_system_exe
        verify_safe_tree_windows(resolved)
        if not open_app:
            _launch.win_native_argv = (windows_system_exe("explorer.exe"), "/select," + str(resolved))
        try:
            return bool(open_path_native(resolved, reveal=not open_app))
        finally:
            _launch.win_native_argv = None
    if sys.platform != "darwin":
        return bool(open_path_native(resolved, reveal=not open_app))
    argv = ["/usr/bin/open", str(resolved)] if open_app else ["/usr/bin/open", "-R", str(resolved)]
    _launch.capability = (tuple(argv), resolved)
    _launch.calendar_export_mode = True
    try:
        check_launch(argv[0], argv)
        result = subprocess.run(argv, timeout=10, check=False, capture_output=True)
        return result.returncode == 0
    except (OSError, PermissionError, subprocess.TimeoutExpired):
        return False
    finally:
        _launch.capability = None
        _launch.calendar_export_mode = False

BLOCKED_OPEN_SUFFIXES = frozenset({
    ".app", ".command", ".pkg", ".mpkg", ".dmg", ".exe", ".msi", ".bat", ".cmd",
    ".vbs", ".vbe", ".scr", ".com", ".pif", ".dll", ".so", ".dylib", ".jar",
    ".apk", ".workflow", ".action", ".scpt", ".applescript", ".terminal",
    ".lnk", ".hta", ".url", ".ps1", ".psm1", ".reg", ".wsf", ".wsh", ".jse",
    ".msc", ".cpl", ".inf", ".scf", ".gadget",
})

TEXT_EDITOR_SUFFIXES = frozenset({
    ".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".c", ".cc",
    ".cpp", ".cxx", ".h", ".hh", ".hpp", ".java", ".kt", ".swift", ".go", ".rs",
    ".rb", ".php", ".r", ".rmd", ".m", ".tex", ".bib", ".sql", ".sh", ".zsh",
    ".bash", ".yaml", ".yml", ".xml", ".toml", ".ini", ".cfg", ".conf", ".log",
    ".css", ".scss", ".less", ".vue", ".svelte", ".json", ".jsonl", ".csv", ".tsv",
    ".md", ".markdown", ".txt", ".rst", ".env", ".gitignore", ".dockerfile",
})


def dispatch_verified(verified, action):
    if action not in ("open_local_file", "reveal_local_file", "open_local_folder"):
        raise ValueError("local_file_invalid_action")
    suffix = verified.path.suffix.lower()
    if action == "open_local_file" and suffix in BLOCKED_OPEN_SUFFIXES:
        raise ValueError("local_file_executable_blocked")
    target = verified.path.parent if action == "open_local_folder" else verified.path
    if sys.platform == "win32":
        from platform_compat import open_path_native, verify_safe_tree_windows, windows_system_exe
        if not verified.unchanged():
            raise PermissionError("rc_file_open_disabled")
        verify_safe_tree_windows(target)
        reveal_mode = action == "reveal_local_file"
        prefer_text = action == "open_local_file" and suffix in TEXT_EDITOR_SUFFIXES
        if reveal_mode:
            _launch.win_native_argv = (windows_system_exe("explorer.exe"), "/select," + str(target))
        elif prefer_text:
            _launch.win_native_argv = (windows_system_exe("notepad.exe"), str(target))
        try:
            if not open_path_native(target, reveal=reveal_mode, prefer_text_editor=prefer_text):
                raise ValueError("local_file_open_failed")
        finally:
            _launch.win_native_argv = None
        return {"ok": True, "status": "OPEN_REQUESTED"}
    # 源码与纯文本文件在 macOS 强制以文本编辑器(-t)打开，绝不触发脚本执行
    open_flags = ["-R"] if action == "reveal_local_file" else (["-t"] if action == "open_local_file" and suffix in TEXT_EDITOR_SUFFIXES else [])
    argv = ["/usr/bin/open"] + open_flags + [str(target)]
    _launch.capability = (tuple(argv), verified)
    try:
        check_launch(argv[0], argv)
        result = subprocess.run(argv, timeout=10, check=False, capture_output=True)
        if result.returncode:
            raise ValueError("local_file_open_failed")
        return {"ok": True, "status": "OPEN_REQUESTED"}
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("local_file_open_failed") from None
    finally:
        _launch.capability = None



def activate():
    global DEMO
    os.umask(0o077)
    args = sys.argv
    root = Path(args[args.index('--root') + 1]).absolute()
    config = Path(os.environ['CAMPUSKEEP_CONFIG']).absolute()
    if root.resolve() != root or config.parent != root.parent or root.name != 'data':
        raise ValueError('rc_isolation_required')
    private = root.parent
    is_mac_ext_vol = (sys.platform == 'darwin' and str(private).startswith('/Volumes/'))
    for path in (private, root, config):
        if sys.platform == 'win32':
            from platform_compat import verify_safe_tree_windows
            verify_safe_tree_windows(path)
        else:
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                raise ValueError('rc_private_permissions_required')
            if is_mac_ext_vol:
                if not os.access(path, os.R_OK | os.W_OK):
                    raise ValueError('rc_private_permissions_required')
            elif info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('rc_private_permissions_required')
    value = json.loads(config.read_text(encoding="utf-8"))
    from demo_semester import enabled as demo_enabled
    DEMO = demo_enabled(root)
    if value.get('demo_semester') and not DEMO:
        raise ValueError('demo_requires_offline_synthetic_config')
    if value.get('data_root') != str(root) or value.get('rc_offline') is not True:
        raise ValueError('rc_config_required')
    channel = value.get('app_channel')
    if channel is not None:
        from app_channels import channel_root
        marker = json.loads((private/'channel.json').read_text(encoding="utf-8"))
        default_root = channel_root(channel).resolve()
        allowed_roots = {default_root}
        ptr_file = default_root / 'storage-location.json'
        if ptr_file.is_file() and not ptr_file.is_symlink():
            try:
                ptr_data = json.loads(ptr_file.read_text(encoding='utf-8'))
                ptr_raw = str(ptr_data.get('base_dir') or '').strip()
                if ptr_raw:
                    allowed_roots.add(Path(ptr_raw).expanduser().resolve())
            except Exception:
                pass
        if channel not in ('beta','stable') or private not in allowed_roots or marker.get('channel') != channel or marker.get('version') != 1:
            raise ValueError('channel_isolation_required')
    (private/'tmp').mkdir(mode=0o700, exist_ok=True)
    (private/'logs').mkdir(mode=0o700, exist_ok=True)
    tempfile.tempdir = str(private/'tmp')
    os.chdir(private)
    # CPython's open audit event omits dir_fd. Validate its actual directory
    # before the event, preserving the existing no-follow atomic writers.
    original_open = os.open
    def guarded_open(path, flags, mode=0o777, *, dir_fd=None):
        if isinstance(path, (str, bytes)) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT):
            target = Path(os.fsdecode(path))
            if not target.is_absolute():
                base = Path(fcntl.fcntl(dir_fd, 50, bytes(1024)).split(b'\0')[0].decode()) if (dir_fd is not None and fcntl is not None) else private
                target = base/target
            if target != Path(os.devnull) and not target.resolve().is_relative_to(private) and not _cloud_write_allowed(target) and not _storage_write_allowed(target):
                raise PermissionError('rc_write_isolation')
        return original_open(path, flags, mode, dir_fd=dir_fd)
    os.open = guarded_open

    def audit(event, args):
        if event in ('socket.connect', 'socket.connect_ex', 'socket.getaddrinfo') and not getattr(_network, 'enabled', False):
            raise PermissionError('rc_network_disabled')
        if event in ('os.system', 'os.posix_spawn', 'os.posix_spawnp'):
            raise PermissionError('rc_process_disabled')
        if event == 'subprocess.Popen':
            check_launch(*args[:2])
        if event == 'sqlite3.connect' and args[0] != ':memory:':
            name = os.fsdecode(args[0])
            original_name=name
            if name.startswith('file:'):
                from urllib.parse import urlsplit, unquote
                name = unquote(urlsplit(name).path)
            if not Path(name).resolve().is_relative_to(private) and not legacy_read_allowed(name,original_name) and not _storage_write_allowed(name):
                raise PermissionError('rc_database_isolation')
        if event == 'open' and isinstance(args[0], (str, bytes)):
            path = Path(os.fsdecode(args[0])).absolute()
            mode, flags = args[1:3]
            writing = isinstance(mode, str) and any(c in mode for c in 'wax+') or isinstance(flags, int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT)
            if ('/Library/Application Support/' in str(path) or 'CityU-Study' in str(path)) and not (channel and path.resolve().is_relative_to(private)) and not (not writing and legacy_read_allowed(path)) and not _storage_write_allowed(path):
                raise PermissionError('rc_formal_data_disabled')
            if writing and path != Path(os.devnull) and not path.resolve().is_relative_to(private) and not _cloud_write_allowed(path) and not _storage_write_allowed(path):
                raise PermissionError('rc_write_isolation')
    sys.addaudithook(audit)
    import settings
    settings.base_dir = lambda: private
    with (private/'logs'/'lifecycle.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'event':'offline_service_start', 'network':'disabled'})+'\n')
    return private


def configure(wb):
    wb.recordings_snapshot = lambda: {'rows':[], 'error':None, 'state':'disabled'}
    original_overview = wb.overview
    from desktop_sync import DesktopSync
    desktop = DesktopSync(wb)
    wb.desktop_sync = desktop
    from desktop_files import DesktopFiles, DesktopDownload
    files = DesktopFiles(wb, desktop)
    download = DesktopDownload(wb, desktop, files)
    from daily_driver import DailyDriver
    daily = DailyDriver(wb, desktop, files, download)
    wb.daily_driver=daily
    from notifier import ReminderNotifier
    notifier = ReminderNotifier(wb, launch_guard=allow_os_notification)
    if not DEMO:
        notifier.start()
    from legacy_import import LegacyImporter
    legacy = LegacyImporter(wb.root)
    from ai_organizer import Organizer
    wb.ai_organizer = Organizer(wb)
    from assignment_intelligence import Intelligence
    wb.assignment_intelligence = Intelligence(wb)
    from channel_credentials import snapshot as connection_snapshot
    from cloud_oauth import CloudQuickConnect
    from app_updater import AppUpdater
    cloud_guard = threading.Lock()
    cloud_runtime = {'status': 'idle', 'message': '', 'started_at': None, 'finished_at': None}

    updater = AppUpdater(
        wb,
        allow_network_ctx=manual_network,
        launch_guard_setter=lambda attr, val: setattr(_launch, attr, val),
    )

    def _on_quick_connected(saved_cfg):
        with wb.lock:
            wb.store.set_setting('cloud_sync_config', saved_cfg)
        try:
            if (desktop.state().get('course_scope') or []):
                start_cloud_sync({'consent': True})
        except ValueError:
            pass

    quick_connect = CloudQuickConnect(
        wb,
        allow_network_ctx=manual_network,
        allow_binary_setter=lambda b: setattr(_launch, 'cloud_rclone_bin', b),
        on_connected=_on_quick_connected,
    )

    def cloud_config():
        with wb.lock:
            saved = wb.store.setting('cloud_sync_config', None)
        if isinstance(saved, dict) and saved.get('type') in ('disabled', 'folder', 'rclone'):
            cfg = dict(saved)
        else:
            cfg_cloud = desktop.config.get('cloud_adapter') if isinstance(desktop.config, dict) else None
            if isinstance(cfg_cloud, dict) and cfg_cloud.get('type') in ('disabled', 'folder', 'rclone'):
                cfg = dict(cfg_cloud)
            else:
                cfg = {'type': 'disabled'}
        # 兼容平滑继承：只要启用了 folder 或 rclone 且用户未显式关闭，默认同步后自动上传云盘
        if 'auto_upload' not in cfg:
            cfg['auto_upload'] = cfg.get('type') in ('folder', 'rclone')
        return cfg

    def cloud_snapshot():
        cfg = cloud_config()
        res_path = wb.root / 'CLOUD_RESULT.json'
        last_result = {}
        try:
            if res_path.is_file():
                last_result = json.loads(res_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            last_result = {}
        progress = None
        prog_path = wb.root / 'CLOUD_PROGRESS.json'
        if cloud_runtime.get('status') == 'running':
            try:
                if prog_path.is_file():
                    raw_prog = json.loads(prog_path.read_text(encoding='utf-8'))
                    if isinstance(raw_prog, dict) and isinstance(raw_prog.get('stats'), dict):
                        progress = raw_prog
            except (OSError, ValueError):
                progress = None
        safe_cfg = {k: cfg.get(k) for k in ('type', 'provider', 'folder', 'remote', 'rclone_bin', 'rclone_config', 'encrypted_config', 'rclone_profile', 'auto_upload') if cfg.get(k) is not None}
        if 'type' not in safe_cfg:
            safe_cfg['type'] = 'disabled'
        if 'auto_upload' not in safe_cfg:
            safe_cfg['auto_upload'] = safe_cfg['type'] in ('folder', 'rclone')
        active_prov = detect_active_cloud_provider(safe_cfg, private_root=wb.root.parent)
        ctype = safe_cfg.get('type')
        remote_folder_name = ''
        if ctype == 'rclone' and safe_cfg.get('remote'):
            rem = str(safe_cfg['remote']).strip().rstrip('/')
            remote_folder_name = rem.split(':', 1)[1].strip('/') if ':' in rem else rem
        elif ctype == 'folder' and safe_cfg.get('folder'):
            remote_folder_name = Path(str(safe_cfg['folder'])).name
        web_urls = {
            'google_drive': 'https://drive.google.com/drive/my-drive',
            'onedrive': 'https://onedrive.live.com/',
            'dropbox': 'https://www.dropbox.com/home',
            'box': 'https://app.box.com/folder/0',
        }
        provider_web_url = web_urls.get(active_prov or '', '')
        if not isinstance(last_result, dict):
            last_result = {}
        lr_status = str(last_result.get('status') or '')
        lr_reason = str(last_result.get('reason') or '')
        health = 'idle'
        warning_message = ''
        if cloud_runtime.get('status') == 'running':
            health = 'running'
        elif ctype == 'rclone':
            if cloud_runtime.get('status') == 'failed' or lr_status == 'unsafe_existing_cloud_mirror' or lr_status.endswith('_failed') or 'timeout' in lr_status:
                health = 'error'
                if lr_reason == 'google_project_rate_limit':
                    warning_message = '上次上传触发了 Google 接口短时限流，等 1 分钟后点「立即续传」即可继续（已传文件不会重传）。'
                elif lr_status == 'unsafe_existing_cloud_mirror':
                    warning_message = '检测到远端目录存在旧版不兼容索引，已安全停止上传以保护你的文件。'
                else:
                    warning_message = '上次云盘上传未完成（请检查网络或代理是否能访问云盘），点击「立即续传」即可增量补齐。'
            elif lr_status in ('local_folder_exported_remote_unverified', 'uploading'):
                health = 'warning'
                warning_message = '上次同步在上传云端前被中断（仅整理到本地，尚未传到云端），点击「立即续传」即可完成上传。'
            elif lr_status == 'remote_check_passed' and cfg.get('remote') and last_result.get('remote') == cfg['remote']:
                health = 'ok'
        elif ctype == 'folder':
            if cloud_runtime.get('status') == 'failed' or lr_status == 'unsafe_existing_cloud_mirror':
                health = 'error'
                warning_message = '上次写入本地云盘目录失败，请确认云盘客户端已运行且文件夹可写。'
            elif lr_status == 'local_folder_exported_remote_unverified' and cfg.get('folder'):
                folder_id = hashlib.sha256(os.fsencode(Path(cfg['folder']).expanduser())).hexdigest()
                if last_result.get('folder_id') == folder_id:
                    health = 'local'
        return dict(
            cloud_runtime,
            config=safe_cfg,
            active_provider=active_prov,
            remote_folder_name=remote_folder_name,
            readable_folder_hint=(f"{remote_folder_name} / 我的课程" if remote_folder_name else '我的课程'),
            provider_web_url=provider_web_url,
            health=health,
            warning_message=warning_message,
            last_result=last_result,
            progress=progress,
            quick_connect=quick_connect.snapshot(),
        )

    def start_cloud_sync(body):
        if body.get('consent') is not True:
            raise ValueError('cloud_consent_required')
        cfg = cloud_config()
        if cfg.get('type') not in ('folder', 'rclone'):
            raise ValueError('cloud_sync_disabled')
        cloud_folder_root = None
        if cfg.get('type') == 'folder':
            if not cfg.get('folder'):
                raise ValueError('cloud_folder_unavailable')
            cloud_folder_root = _safe_cloud_folder(cfg['folder'])
        if cfg.get('type') == 'rclone' and not cfg.get('remote'):
            raise ValueError('cloud_remote_missing')
        with cloud_guard:
            if cloud_runtime['status'] == 'running' or cloud_runtime.get('storage_relocating'):
                raise ValueError('sync_already_running')
            cloud_runtime.update(status='running', message='正在同步本地课件到云盘…', started_at=int(time.time()), finished_at=None)
        def worker():
            import sync as sync_mod
            import settings as settings_mod
            import bridge_runtime
            rclone_bin = None
            try:
                if cfg.get('type') == 'folder' and cloud_folder_root is not None:
                    _cloud_write.root = cloud_folder_root
                    if not cloud_folder_root.exists():
                        cloud_folder_root.mkdir(parents=False, exist_ok=True)
                if cfg.get('type') == 'rclone':
                    try:
                        base_cfg = dict(settings_mod.load_config())
                    except Exception:
                        base_cfg = {'canvas_url': settings_mod.canvas_url()}
                    base_cfg['data_root'] = str(wb.root)
                    base_cfg['cloud_adapter'] = cfg
                    # 桥接层动态读取配置，覆盖必须限定在上传线程整个调用期间。
                    with settings_mod.override_config(base_cfg):
                        rclone_bin = bridge_runtime._binary()
                        _launch.cloud_rclone_bin = rclone_bin
                        with manual_network():
                            outcome = sync_mod.cloud_adapter(cfg).publish(wb.root)
                else:
                    with manual_network():
                        outcome = sync_mod.cloud_adapter(cfg).publish(wb.root)
                expected = ('remote_check_passed' if cfg.get('type') == 'rclone'
                            else 'local_mirror_written_remote_unverified')
                if outcome != expected:
                    raise ValueError('cloud_sync_unexpected_outcome: ' + str(outcome))
                with cloud_guard:
                    cloud_runtime.update(
                        status='success',
                        message='云盘同步与校验已完成。' if outcome == 'remote_check_passed' else '已镜像到本地云盘目录。',
                        finished_at=int(time.time()),
                    )
            except Exception as err:
                with cloud_guard:
                    cloud_runtime.update(status='failed', message=str(err) or 'cloud_sync_failed', finished_at=int(time.time()))
            finally:
                _cloud_write.root = None
                _launch.cloud_rclone_bin = None

        threading.Thread(target=worker, daemon=True).start()
        return {'ok': True, 'cloud_sync': cloud_snapshot()}

    # 后台自动流水线：无论由「打开自动同步 / 定时同步」还是手动触发，
    # 作业同步完成后（包含部分课程无 Files 权限的 partial 容错态）自动推进：
    # 官方多级目录更新 -> 本地增量下载缺失课件 -> 云盘自动镜像/上传
    pipeline_guard = threading.Lock()
    _PIPELINE_DONE_STATES = ('success', 'partial')
    pipeline_seen = {
        'desktop': desktop.state().get('finished_at'),
        'files': files.state().get('finished_at'),
        'download': download.state().get('finished_at'),
    }

    def auto_download_enabled():
        with wb.lock:
            prefs = wb.store.setting('rc4_preferences', {})
        # 平滑默认：未显式关闭时默认开启自动下载缺失课件到本地（已有文件不重复下载）
        return prefs.get('auto_download_files', True) is not False

    def trigger_cloud_if_enabled():
        cfg = cloud_config()
        if cfg.get('type') in ('folder', 'rclone') and cfg.get('auto_upload', True) is True:
            return start_cloud_sync({'consent': True})

    def advance_sync_pipeline(request=None):
        if DEMO:
            return
        with pipeline_guard:
            ds = desktop.state()
            fs = files.state()
            fd = download.state()
            states = {'desktop': ds, 'files': fs, 'download': fd}
            if any(x.get('status') == 'running' for x in states.values()) or cloud_runtime.get('status') == 'running':
                return
            # UI 与后台只认领最新完成的一步，后续失败也会使旧的成功回执失效。
            pending = {key: value['finished_at'] for key, value in states.items()
                       if value.get('finished_at') and value['finished_at'] != pipeline_seen[key]}
            if not pending:
                return
            stage = max(pending, key=pending.get)
            state = states[stage]
            done = state.get('finished_at')
            if state.get('status') not in _PIPELINE_DONE_STATES or (stage == 'desktop' and ds.get('operation') == 'discover'):
                pipeline_seen.update(pending)
                return
            should_download = stage == 'files' and auto_download_enabled()
            if request:
                expected = 'sync_files' if stage == 'desktop' else 'download_course_files' if should_download else 'cloud_sync_run'
                if request['action'] != expected or request.get('after_stage') != stage or request.get('after_sync') != done:
                    return
            if stage == 'desktop':
                scope_ids = [int(c) for c in (ds.get('course_scope') or []) if str(c).isdigit()]
                if not scope_ids:
                    return
                result = files.start({'consent': True, 'courses': scope_ids})
                pipeline_seen.update(pending)
                # 若用户开启了「同步后自动总结新公告/全部」，后台按有界策略触发批量总结
                try:
                    ai_cfg = wb.ai_organizer.snapshot()
                    smode = ai_cfg.get('summary_mode')
                    if ai_cfg.get('enabled') and ai_cfg.get('provider') not in ('', 'disabled', 'mock', None) and smode in ('auto_announcements', 'auto_all'):
                        wb.ai_organizer.summarize_batch(scope='announcements' if smode == 'auto_announcements' else 'all', consent=True)
                except Exception:
                    pass
                return result
            if should_download:
                result = download.start_batch({'consent': True})
                pipeline_seen.update(pending)
                if result.get('status') == 'available':
                    trigger_cloud_if_enabled()
                return result
            result = trigger_cloud_if_enabled()
            pipeline_seen.update(pending)
            return result

    original_pulse = daily.pulse
    def chained_pulse(launch=False):
        res = original_pulse(launch)
        try:
            advance_sync_pipeline()
        except Exception:
            pass
        return res
    daily.pulse = chained_pulse

    def desktop_state():
        return dict(desktop.state(), connection=connection_snapshot(wb, desktop.config))
    def overview():
        with wb.lock:
            from demo_semester import is_runtime_demo_mode
            if is_runtime_demo_mode(wb):
                from app_channels import runtime_info
                demo_view = dict(original_overview())
                demo_view['application'] = dict(runtime_info(wb.root), network_policy='manual_only')
                return demo_view
            view = daily.project(dict(desktop.project(original_overview()), offline_rc=True, desktop_sync=desktop_state(), file_sync=files.state(), file_download=download.state(), cloud_sync=cloud_snapshot(), app_update=updater.snapshot(), workspace_preferences=wb.store.setting("rc4_preferences", {})))
            preferences = wb.store.setting('rc53_task_priorities', {})
            for task in view.get('tasks', []):
                task['home_preference'] = preferences.get(task['key'], 'auto')
                if task['home_preference'] == 'high' and task.get('action_class') not in ('complete','historical'):
                    task['home_visible'] = True
                elif task['home_preference'] == 'normal': task['home_rank'] = 80
            from app_channels import runtime_info
            view['application'] = runtime_info(wb.root)
            auto=view.get('auto_sync',{})
            view['application']['network_policy']='automatic_opt_in' if auto.get('mode')!='manual' and not auto.get('connection_required') and not auto.get('paused_reason') else 'manual_only'
            view['legacy_import_status']=legacy.status()
            # 当 product_experience 已生成精炼 activities 时，对历史海量 news/news_timeline 做有界截断，
            # 防止数千条旧文件变更记录将 /api/state 膨胀到数十 MB 导致启动与页面渲染超时。
            if isinstance(view.get('activities'), list):
                if isinstance(view.get('news'), list) and len(view['news']) > 120:
                    view['news'] = view['news'][:120]
                if isinstance(view.get('news_timeline'), list) and len(view['news_timeline']) > 120:
                    view['news_timeline'] = view['news_timeline'][:120]
            from demo_semester import project as demo_project
            from timetable import project_timetable
            # 读取已同步的 Canvas 官方日历事件（如有），与本机周课表合并透出
            try:
                import sqlite3 as _sq
                from local_files import history_snapshot
                hist_db = wb.root / 'history.sqlite3'
                cal_rows = []
                visible_courses = {c['scope'] for c in view.get('courses', [])}
                seen_events = set()
                if hist_db.is_file():
                    with history_snapshot(wb.root) as _cdb:
                        for (raw_body,) in _cdb.execute("select body from objects where kind='calendar_events' and state in ('visible','locked') order by id"):
                            obj = json.loads(raw_body)
                            if isinstance(obj, dict):
                                context = obj.get('context_code') or ''
                                if context.startswith('course_') and context not in visible_courses:
                                    continue
                                identity = (context, str(obj.get('id')))
                                if identity in seen_events:
                                    continue
                                seen_events.add(identity)
                                cal_rows.append(obj)
                view['calendar_events'] = cal_rows
            except (OSError, ValueError, _sq.Error):
                view['calendar_events'] = []
            view['timetable'] = project_timetable(wb, view)
            view['notifications'] = {'enabled': notifier.enabled(), 'recent': notifier.recent_events()}
            from storage_location import storage_snapshot
            view['storage'] = storage_snapshot(wb)
            # 不在 /api/state 热路径同步阻塞解析全量 PDF（防止有大量本地课件时阻塞 15s+ 触发启动超时）；
            # PDF 解析与 AI 整理按需在用户点击具体作业/操作时执行。
            return demo_project(wb.ai_organizer.project(view), wb.root)
    wb.overview = overview

    def live_status():
        """极速轻量轮询接口（< 4 KB / < 2 ms）：仅返回运行态进度与通知，不触发 Catalog 重扫与全量状态序列化。"""
        from demo_semester import is_runtime_demo_mode
        if is_runtime_demo_mode(wb):
            return {
                'ok': True,
                'demo_mode': True,
                'desktop_sync': {'available': False, 'status': 'demo', 'origin': 'https://canvas.example.invalid'},
                'file_sync': {'status': 'idle'},
                'file_download': {'status': 'idle'},
                'cloud_sync': {'status': 'disabled', 'config': {'type': 'disabled'}},
                'app_update': {'status': 'idle', 'policy': 'manual'},
                'auto_sync': {'mode': 'manual'},
                'notifications': {'enabled': False, 'recent': []},
                'ai_settings': {'enabled': False, 'provider': 'disabled'},
            }
        from storage_location import storage_snapshot
        ai_snap = {}
        try:
            ai_snap = wb.ai_organizer.snapshot()
        except Exception:
            ai_snap = {}
        sched_obj = getattr(daily, 'scheduler', None) or daily
        auto_snap = {}
        try:
            if hasattr(sched_obj, 'snapshot'):
                auto_snap = sched_obj.snapshot()
        except Exception:
            auto_snap = {}
        return {
            'ok': True,
            'desktop_sync': desktop_state(),
            'file_sync': files.state(),
            'file_download': download.state(),
            'cloud_sync': cloud_snapshot(),
            'app_update': updater.snapshot(),
            'auto_sync': auto_snap,
            'notifications': {'enabled': notifier.enabled(), 'recent': notifier.recent_events()},
            'ai_settings': ai_snap,
            'storage': storage_snapshot(wb),
        }
    wb.live_status = live_status

    def state_response_fingerprint():
        # Runtime progress can finish without changing source/index databases.
        return (wb._overview_fingerprint(),
                json.dumps(live_status(), sort_keys=True, ensure_ascii=False))
    wb._state_response_fingerprint = state_response_fingerprint

    original_settings = wb.settings_overview
    def settings_overview():
        value = original_settings()
        from app_channels import runtime_info
        value['application'] = runtime_info(wb.root)
        return dict(value, offline_rc=True, integration_configuration_writable=False,
                    desktop_sync=desktop_state(),
                    note=('同步需课程同意，AI 仅在你确认时整理。Canvas 记录与个人计划分别保存。 / Course-consented sync and explicitly requested AI; source and personal state remain separate.' if desktop.configured else 'RC 离线候选版：仅显示历史资料和保存个人偏好；网络同步、凭据、AI、提醒事项及课堂集成操作禁用。 / Offline RC; external operations disabled.'))
    wb.settings_overview = settings_overview
    original = wb.action

    def action(body):
        from demo_semester import is_runtime_demo_mode
        if is_runtime_demo_mode(wb):
            raise ValueError('demo_mode_read_only')
        # 任何写入/状态变更操作前先使只读概览底盘缓存失效，保证紧随其后的 /api/state 100% 反映最新结果
        wb._overview_cache = None
        name = body.get('action')
        if DEMO and name not in {'task','task_save_status','add_task','new_task','bulk_tasks','undo_tasks',
                                'activity_read','activity_priority','favorite_file','task_home_priority',
                                'workspace_preferences','open_local_file','reveal_local_file','open_courses_folder',
                                'preview_local_file','preview_item','read_text','reminders_preferences',
                                'read_changes','semester_archive_preview','semester_archive_export','reveal_archive_export',
                                'export_calendar_ics','timetable_save','timetable_delete','timetable_import_ics'}:
            raise ValueError('demo_external_capability_disabled')
        if name in ('sync_files', 'download_course_files', 'cloud_sync_run') and ('after_stage' in body or 'after_sync' in body):
            if body.get('consent') is not True:
                raise ValueError('sync_consent_required')
            return advance_sync_pipeline(body) or {'ok': True, 'status': 'already_started'}
        if name == 'timetable_save':
            from timetable import save_entry
            return save_entry(wb, body)
        if name == 'timetable_delete':
            from timetable import delete_entry
            return delete_entry(wb, body.get('id'))
        if name == 'timetable_import_ics':
            from timetable import import_ics
            return import_ics(wb, body.get('ics_text', ''), courses=wb.overview().get('courses', []), replace_ics=bool(body.get('replace_ics')))
        if name == 'notification_settings':
            return notifier.set_enabled(bool(body.get('enabled', True)))
        if name == 'test_notification':
            from notifier import send_os_notification
            ok = send_os_notification('CampusKeep 通知测试', '原生桌面提醒已就绪，到期任务将准时提示你。', launch_guard=allow_os_notification)
            return {'ok': True, 'delivered': bool(ok)}
        if name == 'add_task_to_apple_calendar':
            import settings
            from notifier import build_single_task_ics
            key = str(body.get('key') or '').strip()
            task = next((t for t in wb.store.tasks() if t.get('key') == key), None)
            if not task:
                raise ValueError('task_not_found')
            if body.get('personal_due') is not None:
                task = dict(task, personal_due=body.get('personal_due'))
            if body.get('note') is not None:
                task = dict(task, note=body.get('note'))
            payload = build_single_task_ics(task)
            base_root = wb.root.parent if wb.root.name == 'data' else Path(settings.base_dir())
            export_dir = base_root / 'exports'
            export_dir.mkdir(parents=True, exist_ok=True)
            out_path = export_dir / 'CampusKeep-提醒日程.ics'
            out_path.write_bytes(payload)
            opened = bool(dispatch_calendar_reveal(out_path, open_app=True))
            return {'ok': True, 'path': str(out_path), 'opened': opened}
        if name == 'export_calendar_ics':
            import settings
            from calendar_export import export_ics_bytes
            mode = str(body.get('mode') or 'both')
            payload = export_ics_bytes(wb.overview(), mode=mode)
            base_root = wb.root.parent if wb.root.name == 'data' else Path(settings.base_dir())
            export_dir = base_root / 'exports'
            export_dir.mkdir(parents=True, exist_ok=True)
            out_path = export_dir / 'CampusKeep-日历.ics'
            out_path.write_bytes(payload)
            revealed = False
            try:
                revealed = bool(dispatch_calendar_reveal(out_path))
            except Exception:
                revealed = False
            return {
                'ok': True,
                'path': str(out_path),
                'display_path': 'exports/CampusKeep-日历.ics',
                'revealed': revealed,
            }
        if name == 'open_courses_folder':
            if set(body) != {'action'}:
                raise ValueError('local_file_invalid_action')
            return dispatch_courses_folder(wb.root)
        if name == 'semester_archive_preview':
            from semester_archive import preview_archive
            return preview_archive(wb, scopes=body.get('scopes'))
        if name == 'semester_archive_export':
            from semester_archive import export_archive
            return export_archive(
                wb,
                scopes=body.get('scopes'),
                include_files=bool(body.get('include_files', True)),
                include_notes=bool(body.get('include_notes', True)),
                create_zip=bool(body.get('create_zip', True)),
            )
        if name == 'reveal_archive_export':
            from semester_archive import reveal_archive
            return reveal_archive(wb, body.get('archive_id'))
        if name == 'setup_canvas':
            from channel_credentials import setup
            return setup(wb,desktop,body)
        if name == 'prepare_canvas_access':
            from channel_credentials import prepare
            return prepare(wb,desktop.config,body)
        if name == 'authorize_canvas_access':
            from channel_credentials import authorize
            return authorize(wb,desktop.config,body)
        if name == 'reuse_canvas_connection':
            from channel_credentials import reuse
            return reuse(wb,desktop.config,body)
        if name == 'canvas_credential':
            from channel_credentials import save
            return save(wb, desktop.config, body)
        if name == 'legacy_import_preview':
            with wb.lock: return {'ok':True,'preview':legacy.preview()}
        if name == 'legacy_import_apply':
            if body.get('confirm') is not True: raise ValueError('legacy_explicit_choices_required')
            with wb.lock:
                result=legacy.apply(body.get('snapshot_id'),body.get('choices'))
                wb.store.export_tasks()
                return {'ok':True,'result':{k:result.get(k) for k in ('receipt_id','status','changed','repeated')}}
        if name == 'legacy_import_undo':
            with wb.lock:
                result=legacy.undo(body.get('receipt_id'))
                wb.store.export_tasks()
                return {'ok':True,'result':{k:result.get(k) for k in ('receipt_id','status','changed','repeated')}}
        if name == 'requirements_review':
            with wb.lock:
                view = wb.assignment_intelligence.project(wb.overview())
                return wb.assignment_intelligence.action(body, view=view)
        if name == 'ai_settings': return wb.ai_organizer.save(body)
        if name == 'ai_test': return wb.ai_organizer.test(body)
        if name == 'ai_preview': return wb.ai_organizer.preview(body)
        if name == 'ai_clear': return wb.ai_organizer.clear(body)
        if name == 'ai_edit': return wb.ai_organizer.edit(body)
        if name == 'ai_summarize': return wb.ai_organizer.summarize(body)
        if name == 'ai_summarize_batch': return wb.ai_organizer.summarize_batch(scope=body.get('scope', 'announcements'), consent=body.get('consent') is True)
        if name == 'ai_oauth_start': return wb.ai_organizer.oauth_start(body)
        if name == 'ai_oauth_cancel': return wb.ai_organizer.oauth_cancel()
        if name == 'ai_oauth_import_local': return wb.ai_organizer.oauth_import_local(body)
        if name == 'ai_oauth_disconnect': return wb.ai_organizer.oauth_disconnect(body)
        if name == 'task_home_priority':
            with wb.lock:
                if body.get('value') not in ('auto','high','normal','hidden') or not any(t['key']==body.get('key') for t in wb.overview().get('tasks', [])): raise ValueError('invalid_priority')
                values = wb.store.setting('rc53_task_priorities', {})
                values[body['key']] = body['value']
                wb.store.set_setting('rc53_task_priorities', values)
            return {'ok': True}
        if name in ('activity_read','activity_priority','favorite_file'):
            from product_experience import action as experience_action
            return experience_action(wb,body)
        if name == 'configure_auto_sync': return daily.configure(body)
        if name == 'task': return daily.edit(body)
        if name == 'auto_sync_tick': return daily.tick(body.get('launch') is True)
        if name == 'bulk_tasks': return daily.bulk(body)
        if name == 'undo_tasks': return daily.undo(body)
        if name == 'read_changes':
            with wb.lock:
                seen=set(wb.store.setting('rc5_seen_changes', []))
                from daily_driver import changes
                valid={r['id'] for r in changes(wb.root,set())}
                selected=body.get('ids',[])
                if not isinstance(selected,list) or not set(selected)<=valid: raise ValueError('invalid_changes')
                wb.store.set_setting('rc5_seen_changes', sorted(seen|set(selected)))
            return {'ok':True}
        if name == 'workspace_preferences':
            allowed_keys = {'density', 'theme', 'welcome_dismissed', 'setup_wizard_completed', 'auto_download_files', 'course_tones'}
            values = {k: body[k] for k in allowed_keys if k in body}
            if not values or set(body) - ({'action'} | allowed_keys): raise ValueError('invalid_preferences')
            if 'welcome_dismissed' in values and type(values['welcome_dismissed']) is not bool: raise ValueError('invalid_preferences')
            if 'setup_wizard_completed' in values and type(values['setup_wizard_completed']) is not bool: raise ValueError('invalid_preferences')
            if 'auto_download_files' in values and type(values['auto_download_files']) is not bool: raise ValueError('invalid_preferences')
            if 'density' in values and values['density'] not in ('compact','comfortable'): raise ValueError('invalid_density')
            if 'theme' in values and values['theme'] not in ('light','dark','system'): raise ValueError('invalid_theme')
            if 'course_tones' in values:
                raw_tones = values['course_tones']
                if not isinstance(raw_tones, dict) or len(raw_tones) > 80:
                    raise ValueError('invalid_preferences')
                cleaned_tones = {}
                valid_idx = {str(i) for i in range(12)}
                for k, v in raw_tones.items():
                    sv = str(v).strip()
                    if not isinstance(k, str) or not 1 <= len(k) <= 64 or (sv not in valid_idx and not re.fullmatch(r'#[0-9a-fA-F]{6}', sv)):
                        raise ValueError('invalid_preferences')
                    cleaned_tones[k] = sv.lower() if sv.startswith('#') else sv
                values['course_tones'] = cleaned_tones
            with wb.lock:
                prev = wb.store.setting('rc4_preferences', {})
                if 'course_tones' in values and isinstance(prev.get('course_tones'), dict):
                    values['course_tones'] = {**prev['course_tones'], **values['course_tones']}
                wb.store.set_setting('rc4_preferences', {**prev, **values})
            return {'ok': True}
        if name == 'cloud_sync_settings':
            ctype = body.get('type')
            if ctype not in ('disabled', 'folder', 'rclone'):
                raise ValueError('unsupported_cloud_adapter')
            allowed = {'action', 'type', 'provider', 'folder', 'remote', 'rclone_bin', 'rclone_config', 'encrypted_config', 'rclone_profile', 'auto_upload'}
            if set(body) - allowed:
                raise ValueError('invalid_preferences')
            prev_cfg = cloud_config()
            cfg = {'type': ctype}
            for k in ('provider', 'folder', 'remote', 'rclone_bin', 'rclone_config', 'rclone_profile'):
                v = body.get(k)
                if isinstance(v, str) and v.strip():
                    cfg[k] = v.strip()
            if isinstance(body.get('encrypted_config'), bool):
                cfg['encrypted_config'] = body['encrypted_config']
            # 保留既有的一键 OAuth rclone 绑定凭据与加密元数据（当未更换 remote 且前端表单未显式覆盖时）
            if ctype == 'rclone' and prev_cfg.get('type') == 'rclone':
                same_remote = not cfg.get('remote') or cfg.get('remote') == prev_cfg.get('remote')
                if same_remote:
                    for keep_k in ('provider', 'remote', 'rclone_bin', 'rclone_config', 'encrypted_config', 'rclone_profile'):
                        if keep_k not in cfg and keep_k not in body and prev_cfg.get(keep_k) is not None:
                            cfg[keep_k] = prev_cfg[keep_k]
            if isinstance(body.get('auto_upload'), bool):
                cfg['auto_upload'] = body['auto_upload']
            else:
                cfg['auto_upload'] = ctype in ('folder', 'rclone')
            if ctype == 'folder':
                _safe_cloud_folder(cfg.get('folder'))
            if ctype == 'rclone' or 'remote' in cfg:
                from bridge_runtime import validate_remote
                validate_remote(cfg.get('remote'))
            if cfg.get('rclone_bin'):
                binary = Path(cfg['rclone_bin']).expanduser()
                resolved = binary.resolve()
                standard = {Path('/usr/bin/rclone'), Path('/usr/local/bin/rclone'), Path('/opt/homebrew/bin/rclone')}
                if sys.platform == 'win32':
                    pf = os.environ.get('ProgramFiles')
                    standard = {Path(pf) / 'rclone' / 'rclone.exe'} if pf else set()
                if resolved.is_relative_to(wb.root.parent.resolve()):
                    if not resolved.is_file() or not os.access(resolved, os.X_OK):
                        raise ValueError('cloud_rclone_bin_invalid')
                    cfg['rclone_bin'] = str(resolved)
                elif binary not in standard or resolved.name != binary.name:
                    raise ValueError('cloud_rclone_bin_invalid')
            with wb.lock:
                wb.store.set_setting('cloud_sync_config', cfg)
            if ctype == 'disabled':
                with cloud_guard:
                    if cloud_runtime.get('status') != 'running':
                        cloud_runtime.update(status='idle', message='已关闭云盘同步，课件仅保存在本机。')
            return {'ok': True, 'cloud_sync': cloud_snapshot()}
        if name == 'cloud_sync_run':
            return start_cloud_sync(body)
        if name == 'detect_cloud_folders':
            return {'ok': True, 'folders': detect_cloud_folders()}
        if name == 'cloud_quick_connect_start':
            qc = quick_connect.start(body.get('provider'), consent=body.get('consent') is True)
            return {'ok': True, 'quick_connect': qc, 'cloud_sync': cloud_snapshot()}
        if name == 'cloud_quick_connect_cancel':
            qc = quick_connect.cancel()
            return {'ok': True, 'quick_connect': qc, 'cloud_sync': cloud_snapshot()}
        if name == 'app_update_policy':
            return {'ok': True, 'app_update': updater.set_policy(body.get('policy'))}
        if name == 'check_app_update':
            return {'ok': True, 'app_update': updater.check(manual=body.get('manual') is True)}
        if name == 'install_app_update':
            if body.get('consent') is not True:
                raise ValueError('update_consent_required')
            return {'ok': True, 'app_update': updater.download_and_stage(auto_apply=body.get('auto_apply', True) is not False)}
        if name == 'apply_app_update':
            if body.get('consent') is not True:
                raise ValueError('update_consent_required')
            return {'ok': True, 'app_update': updater.apply_staged()}
        if name == 'pick_storage_folder':
            from storage_location import pick_folder_native
            chosen = pick_folder_native(initial_dir=str(Path(wb.root).parent), launch_guard_setter=_set_launch_guard)
            return {'ok': True, 'path': chosen, 'cancelled': chosen is None}
        if name == 'set_storage_location':
            with cloud_guard:
                if (desktop.state().get('status') == 'running'
                        or files.state().get('status') == 'running'
                        or download.state().get('status') == 'running'
                        or cloud_runtime.get('status') == 'running'
                        or cloud_runtime.get('storage_relocating')):
                    raise ValueError('storage_busy_sync_running')
                cloud_runtime['storage_relocating'] = True
            try:
                from storage_location import relocate_storage
                return relocate_storage(
                    wb,
                    body.get('target_dir'),
                    migrate_existing=bool(body.get('migrate_existing', True)),
                    write_scope_ctx=allow_storage_write,
                )
            finally:
                with cloud_guard:
                    cloud_runtime['storage_relocating'] = False
        if name == 'restart_app_for_storage':
            from storage_location import schedule_restart_for_storage
            return schedule_restart_for_storage(wb, launch_guard_setter=_set_launch_guard)
        if name == 'sync_files':
            if download.state().get('status') == 'running': raise ValueError('sync_already_running')
            return files.start(body)
        if name == 'download_file' and desktop.config.get('rc41') is True:
            return download.start(body)
        if name == 'download_course_files' and desktop.config.get('rc41') is True:
            return download.start_batch(body)
        if name in ('discover_courses','select_courses'):
            if files.state().get('status')=='running' or download.state().get('status')=='running': raise ValueError('sync_already_running')
            if name == 'discover_courses':
                return desktop.discover(body)
            res = desktop.select_courses(body)
            # 改选课后同步更新已开启的自动同步课程列表，避免自动同步因旧课程范围不匹配而悄悄暂停
            try:
                sched_obj = getattr(daily, 'scheduler', None) or daily
                if hasattr(sched_obj, 'preferences') and hasattr(sched_obj, 'configure'):
                    prefs = sched_obj.preferences()
                    new_scope = [int(c) for c in (desktop.state().get('course_scope') or []) if str(c).isdigit()]
                    if prefs.get('mode') in ('launch', 'periodic') and new_scope:
                        sched_obj.configure({
                            'mode': prefs['mode'],
                            'interval': prefs.get('interval', 120),
                            'courses': new_scope,
                            'consent': True,
                            'recovery_consent': prefs.get('recovery_policy') == 'bounded_v1',
                        })
            except Exception:
                pass
            return res
        if name == 'manual_sync':
            if files.state().get('status') == 'running' or download.state().get('status') == 'running':
                raise ValueError('sync_already_running')
            return desktop.start(body)
        local = ('open_local_file', 'reveal_local_file', 'open_local_folder', 'copy_local_file')
        if name in local or name == 'open' and body.get('kind') == 'deck':
            # No caller path, URL, process argument or virtual folder ID is accepted.
            expected = {'action', 'key', 'kind'} if name == 'open' else {'action', 'key'}
            if set(body) != expected or not isinstance(body.get('key'), str):
                raise ValueError('local_file_invalid_action')
            from local_files import Catalog
            from settings import canvas_url
            with wb.lock:
                handle = wb.deck_file(body['key']) if name == 'open' else Catalog(wb.root, canvas_url()).open_verified(body['key'])
                with handle as verified:
                    if name == 'copy_local_file':
                        return {'ok': True, 'path': str(verified.path), 'status': 'VERIFIED_PATH'}
                    result=dispatch_verified(verified, 'open_local_file' if name == 'open' else name)
                    if name in ('open_local_file','open'):
                        import time
                        recent=wb.store.setting('rc52_recent_files',{})
                        recent[body['key']]=time.time()
                        wb.store.set_setting('rc52_recent_files',dict(sorted(recent.items(),key=lambda r:r[1],reverse=True)[:60]))
                    return result
        if name not in ('task', 'task_save_status', 'add_task', 'read_news', 'step_check'):
            raise ValueError('rc_offline_operation_disabled')
        return original(body)
    wb.action = action
