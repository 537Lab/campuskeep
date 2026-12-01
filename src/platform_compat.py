"""跨平台兼容层（macOS / Windows / Linux）。

保持 macOS 既有安全语义完全不变，同时为 Windows 提供：
- 基于 %LOCALAPPDATA% 的规范应用目录；
- msvcrt 文件锁；
- Junction / Reparse Point 检测与逐级路径验证；
- explorer.exe / os.startfile 原生文件打开与资源管理器定位。
"""
import hashlib
import ipaddress
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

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
    override = (os.environ.get('CAMPUSKEEP_BASE_DIR') or '').strip()
    if override and app_name == 'CampusKeep':
        return Path(override).expanduser()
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


_WINDOWS_RESERVED_STEMS = frozenset({
    'con', 'prn', 'aux', 'nul',
    *(f'com{i}' for i in range(1, 10)),
    *(f'lpt{i}' for i in range(1, 10)),
})
_SUPERSCRIPT_DIGITS = str.maketrans({'¹': '1', '²': '2', '³': '3'})


def _utf16_units(text):
    """计算字符串在 Windows UTF-16LE 下的代码单元长度（用于 MAX_PATH 精确预算）。"""
    return len(str(text).encode('utf-16-le')) // 2


def _truncate_utf16(text, max_units):
    """按 UTF-16 代码单元安全截断字符串，避免代理对撕裂或扩展汉字超长。"""
    if max_units <= 0:
        return ''
    s = str(text)
    if _utf16_units(s) <= max_units:
        return s
    out = []
    used = 0
    for ch in s:
        w = 2 if ord(ch) > 0xFFFF else 1
        if used + w > max_units:
            break
        out.append(ch)
        used += w
    return ''.join(out)


def _is_windows_reserved_name(name):
    """检测是否命中 Windows 保留设备名（忽略大小写、扩展名、尾空格及上标数字）。"""
    stem = str(name).split('.', 1)[0].rstrip(' .').translate(_SUPERSCRIPT_DIGITS).lower()
    return stem in _WINDOWS_RESERVED_STEMS


def sanitize_filename_segment(name, fallback='unnamed', max_utf16_units=140, pattern=None):
    """生成跨平台安全单段文件名：过滤禁用字符、Windows 保留设备名、尾点与 UTF-16 超长。"""
    raw = str(name or '')
    rx = pattern or re.compile(r'[^\w.() -]')
    cleaned = rx.sub('_', raw).strip('. ')
    if not cleaned or cleaned in ('.', '..'):
        cleaned = fallback
    # 拆分主干与合理扩展名（保留最后一个长度 <= 16 的扩展名）
    dot = cleaned.rfind('.')
    if 0 < dot < len(cleaned) - 1 and len(cleaned) - dot <= 16:
        stem, ext = cleaned[:dot], cleaned[dot:]
    else:
        stem, ext = cleaned, ''
    ext = ext.rstrip('. ')
    ext_units = _utf16_units(ext)
    if ext_units >= max_utf16_units:
        ext = ''
        ext_units = 0
    stem_budget = max(1, max_utf16_units - ext_units)
    stem = _truncate_utf16(stem, stem_budget).rstrip('. ')
    if not stem or stem in ('.', '..'):
        stem = fallback
    candidate = (stem + ext).strip('. ')
    if not candidate or candidate in ('.', '..'):
        candidate = fallback
    if _is_windows_reserved_name(candidate):
        candidate = '_' + _truncate_utf16(candidate, max(1, max_utf16_units - 1)).rstrip('. ')
    return candidate or fallback


def fit_path_for_windows(parent_dir, filename, reserve_suffix_units=48, max_path_units=252):
    """按 Windows MAX_PATH (260 UTF-16 单元) 预算最终及临时路径长度，超限时缩短末段并保留扩展名与短哈希。"""
    parent_str = str(Path(parent_dir))
    sep_units = 1
    parent_units = _utf16_units(parent_str) + sep_units
    budget = max_path_units - parent_units - max(0, int(reserve_suffix_units))
    if budget < 16:
        if sys.platform == 'win32':
            raise ValueError('local_path_too_long')
        return Path(parent_dir) / filename
    if _utf16_units(filename) <= budget:
        return Path(parent_dir) / filename
    dot = filename.rfind('.')
    if 0 < dot < len(filename) - 1 and _utf16_units(filename[dot:]) <= min(16, budget - 10):
        stem, ext = filename[:dot], filename[dot:]
    else:
        stem, ext = filename, ''
    tag = '-' + hashlib.sha256(filename.encode('utf-8', errors='replace')).hexdigest()[:8]
    stem_budget = max(1, budget - _utf16_units(ext) - _utf16_units(tag))
    short_stem = _truncate_utf16(stem, stem_budget).rstrip('. ') or 'file'
    fitted = f'{short_stem}{tag}{ext}'.rstrip('. ')
    if _is_windows_reserved_name(fitted):
        fitted = '_' + fitted
    return Path(parent_dir) / fitted


def atomic_replace_with_retry(src, dst, retries=6):
    """原子替换文件；在 Windows 遇杀软/索引器瞬时共享冲突 (PermissionError) 时做短有界退避重试，耗尽后必抛出异常。"""
    delays = (0.03, 0.05, 0.08, 0.1, 0.12, 0.15)
    total = max(1, int(retries))
    for attempt in range(total):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if sys.platform != 'win32' or attempt >= total - 1:
                raise
            time.sleep(delays[min(attempt, len(delays) - 1)])


def _trusted_windows_dir():
    """获取可信的 Windows 系统根目录（Windows 真机严格通过 kernel32 API 获取，失败关闭，绝不信任环境变量）。"""
    if sys.platform == 'win32':
        import ctypes
        windll = getattr(ctypes, 'windll', None)
        if windll is not None:
            buf = ctypes.create_unicode_buffer(260)
            n = windll.kernel32.GetSystemWindowsDirectoryW(buf, 260)
            if not n or not buf.value:
                raise RuntimeError('windows_system_dir_unavailable')
            cand = PureWindowsPath(buf.value)
            if not cand.is_absolute() or not cand.drive or '..' in cand.parts:
                raise RuntimeError('windows_system_dir_unavailable')
            return cand
    return PureWindowsPath(r'C:\Windows')


def windows_system_exe(name):
    """定位 Windows 可信系统目录下的固定可执行文件绝对路径（仅用于 powershell/explorer/notepad）。"""
    windir = _trusted_windows_dir()
    key = str(name or '').lower()
    mapping = {
        'powershell.exe': windir / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe',
        'powershell': windir / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe',
        'explorer.exe': windir / 'explorer.exe',
        'notepad.exe': windir / 'System32' / 'notepad.exe',
    }
    candidate = mapping.get(key)
    if candidate is not None:
        return str(candidate)
    raise ValueError('unsupported_windows_system_exe')


def is_loopback_url(url):
    """判断目标 URL 是否指向本机回环地址（含 localhost、IPv4/IPv6 回环、::ffff:127.x 与短写 127.1）。"""
    if not url:
        return False
    try:
        host = (urlsplit(str(url)).hostname or '').strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback:
            return True
        mapped = getattr(ip, 'ipv4_mapped', None)
        if mapped is not None and mapped.is_loopback:
            return True
        return False
    except ValueError:
        pass
    # 识别 inet_aton 短写回环（例如 127.1 / 0x7f000001）
    try:
        packed = socket.inet_aton(host)
        return ipaddress.IPv4Address(packed).is_loopback
    except OSError:
        return False


def _normalize_http_proxy(value):
    """规范化代理字符串，仅接受 http/https 代理，安全过滤 socks5 等 urllib 不支持的协议。"""
    text = str(value or '').strip()
    if not text:
        return None
    if '://' not in text:
        text = 'http://' + text
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.hostname:
        return None
    return text


def _raw_system_and_env_proxies():
    """读取系统与环境代理；当仅设置了 NO_PROXY 导致 urllib.getproxies() 短路跳过系统代理时，自动补回系统代理。"""
    merged = {}
    try:
        primary = urllib.request.getproxies() or {}
        for k, v in primary.items():
            if v:
                merged[str(k).lower()] = v
    except Exception:
        pass
    # Python 的 urllib.getproxies() 在环境变量仅含 NO_PROXY 时会返回 {'no': '...'} 而跳过系统代理，此时补回系统原生代理
    has_proto = any(k != 'no' and merged.get(k) for k in merged)
    if not has_proto and 'no' in merged:
        for fn_name in ('getproxies_registry', 'getproxies_macosx_sysconf'):
            fn = getattr(urllib.request, fn_name, None)
            if callable(fn):
                try:
                    sys_p = fn() or {}
                    for k, v in sys_p.items():
                        kl = str(k).lower()
                        if kl != 'no' and v and kl not in merged:
                            merged[kl] = v
                except Exception:
                    pass
    return merged


def safe_http_proxies(url=None):
    """返回仅包含合法 http/https 代理的字典；回环地址或命中 bypass 返回空字典直连。"""
    if url and is_loopback_url(url):
        return {}
    host = None
    if url:
        try:
            host = (urlsplit(str(url)).hostname or '').strip()
        except ValueError:
            host = None
    if host:
        try:
            if urllib.request.proxy_bypass(host):
                return {}
        except Exception:
            pass
    raw = _raw_system_and_env_proxies()
    cleaned = {}
    fallback_all = _normalize_http_proxy(raw.get('all'))
    for scheme in ('http', 'https'):
        candidate = _normalize_http_proxy(raw.get(scheme)) or fallback_all
        if candidate:
            cleaned[scheme] = candidate
    return cleaned


class _SafeProxyHandler(urllib.request.ProxyHandler):
    """逐请求执行回环地址直连与 proxy_bypass 判定，防止复用 Opener 或重定向时劫持本机请求。"""

    def proxy_open(self, req, proxy, type):
        full_url = getattr(req, 'full_url', '')
        if is_loopback_url(full_url):
            return None
        try:
            host = (urlsplit(full_url).hostname or '').strip()
            if host and urllib.request.proxy_bypass(host):
                return None
        except Exception:
            pass
        return super().proxy_open(req, proxy, type)


def safe_proxy_handler(url=None):
    """构建安全 ProxyHandler：屏蔽 socks5 导致的 unknown url type 崩溃并逐请求防止本机回环被劫持。"""
    return _SafeProxyHandler(safe_http_proxies(url))


def build_safe_opener(*handlers, url=None, ssl_context=None):
    """构建带安全 HTTP/HTTPS 代理过滤与标准 TLS 校验的 urllib Opener。"""
    items = [safe_proxy_handler(url)]
    if ssl_context is not None:
        items.append(urllib.request.HTTPSHandler(context=ssl_context))
    elif not any(isinstance(h, urllib.request.HTTPSHandler) for h in handlers):
        items.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    items.extend(handlers)
    return urllib.request.build_opener(*items)


def open_path_native(target, reveal=False, prefer_text_editor=False):
    """使用系统原生方式打开文件或在资源管理器/Finder 中定位。"""
    target = Path(target)
    if sys.platform == 'darwin':
        argv = ['/usr/bin/open'] + (['-R'] if reveal else []) + [str(target)]
        res = subprocess.run(argv, timeout=10, check=False, capture_output=True)
        return res.returncode == 0
    if sys.platform == 'win32':
        if reveal:
            explorer = windows_system_exe('explorer.exe')
            res = subprocess.run([explorer, '/select,' + str(target)], timeout=10, check=False, capture_output=True)
            return res.returncode in (0, 1)
        if prefer_text_editor:
            notepad = windows_system_exe('notepad.exe')
            subprocess.Popen([notepad, str(target)])
            return True
        os.startfile(str(target))  # type: ignore[attr-defined]
        return True
    opener = 'xdg-open'
    dest = target.parent if (reveal and target.is_file()) else target
    res = subprocess.run([opener, str(dest)], timeout=10, check=False, capture_output=True)
    return res.returncode == 0
