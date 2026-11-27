"""跨平台兼容层（macOS / Windows / Linux）。

保持 macOS 既有安全语义完全不变，同时为 Windows 提供：
- 基于 %LOCALAPPDATA% 的规范应用目录；
- msvcrt 文件锁；
- Junction / Reparse Point 检测与逐级路径验证；
- explorer.exe / os.startfile 原生文件打开与资源管理器定位。
"""
import os
import subprocess
import sys
from pathlib import Path

try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

try:
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None


def is_windows():
    return sys.platform == 'win32'


def platform_name():
    if sys.platform == 'darwin':
        return 'macos'
    if sys.platform == 'win32':
        return 'windows'
    return 'linux'


def default_base_dir(app_name='CampusKeep'):
    if sys.platform == 'darwin':
        from settings import user_home
        return user_home() / 'Library' / 'Application Support' / app_name
    if sys.platform == 'win32':
        local = os.environ.get('LOCALAPPDATA') or os.environ.get('APPDATA')
        if local:
            return Path(local) / app_name
        return Path.home() / 'AppData' / 'Local' / app_name
    return Path.home() / '.local' / 'share' / app_name


def is_reparse_or_symlink(path):
    """检测符号链接或 Windows NTFS Reparse Point / Junction。"""
    p = Path(path)
    if p.is_symlink():
        return True
    if sys.platform == 'win32':
        try:
            info = os.lstat(p)
            attrs = getattr(info, 'st_file_attributes', 0)
            if attrs & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT
                return True
        except OSError:
            return True
    return False


def verify_safe_tree_windows(path):
    """在 Windows 下逐级检查路径各分量，拒绝符号链接、Junction 与 '..'。"""
    p = Path(path).absolute()
    if '..' in p.parts:
        raise ValueError('unsafe_path_component')
    cursor = Path(p.anchor)
    for part in p.parts[1:]:
        cursor = cursor / part
        if os.path.lexists(cursor) and is_reparse_or_symlink(cursor):
            raise ValueError('unsafe_reparse_point')
    return p


def safe_chmod(path, mode):
    """POSIX 设置严格权限；Windows 上跳过不兼容的权限位。"""
    if sys.platform != 'win32':
        os.chmod(path, mode)


def lock_file(file_or_fd, exclusive=True, nonblocking=False):
    """跨平台文件锁（POSIX 使用 flock，Windows 使用 msvcrt.locking）。"""
    fd = file_or_fd.fileno() if hasattr(file_or_fd, 'fileno') else int(file_or_fd)
    if _fcntl is not None:
        flags = _fcntl.LOCK_EX if exclusive else _fcntl.LOCK_SH
        if nonblocking:
            flags |= _fcntl.LOCK_NB
        _fcntl.flock(fd, flags)
        return
    if _msvcrt is not None:
        mode = _msvcrt.LK_NBLCK if nonblocking else _msvcrt.LK_LOCK
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            _msvcrt.locking(fd, mode, 1)
        except OSError as error:
            if nonblocking:
                raise BlockingIOError('file_locked') from error
            raise
        finally:
            os.lseek(fd, pos, os.SEEK_SET)
        return
    raise RuntimeError('file_locking_unavailable')


def unlock_file(file_or_fd):
    fd = file_or_fd.fileno() if hasattr(file_or_fd, 'fileno') else int(file_or_fd)
    if _fcntl is not None:
        _fcntl.flock(fd, _fcntl.LOCK_UN)
        return
    if _msvcrt is not None:
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            os.lseek(fd, pos, os.SEEK_SET)


def open_path_native(target, reveal=False):
    """使用系统原生方式打开文件或在资源管理器/Finder 中定位。"""
    target = Path(target)
    if sys.platform == 'darwin':
        argv = ['/usr/bin/open'] + (['-R'] if reveal else []) + [str(target)]
        res = subprocess.run(argv, timeout=10, check=False, capture_output=True)
        return res.returncode == 0
    if sys.platform == 'win32':
        if reveal:
            res = subprocess.run(['explorer.exe', '/select,' + str(target)], timeout=10, check=False, capture_output=True)
            return res.returncode in (0, 1)
        os.startfile(str(target))  # type: ignore[attr-defined]
        return True
    opener = 'xdg-open'
    dest = target.parent if (reveal and target.is_file()) else target
    res = subprocess.run([opener, str(dest)], timeout=10, check=False, capture_output=True)
    return res.returncode == 0
