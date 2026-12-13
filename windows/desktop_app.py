#!/usr/bin/env python3
"""CampusKeep Windows 桌面应用启动器。

支持两种模式：
1. 默认工作区模式：默认数据保存在 %LOCALAPPDATA%\\CampusKeep（也支持通过 --base-dir、CAMPUSKEEP_BASE_DIR 或程序同级 campuskeep-base-dir.txt 指定外接盘等自定义目录），自动初始化配置、启动本地安全回环服务，并以系统内置 WebView2 渲染真正的独立原生桌面应用窗口（无外部浏览器壳，极少数缺失 WebView2 的系统自动降级到浏览器模式）。
2. 合成演示模式（--demo）：在独立子目录构建 3 门课、20 个作业的离线演示学期，零配置即可体验 CampusKeep 6.0 全部功能。
"""
import argparse
import ctypes
import hashlib
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import webbrowser
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent if (HERE.parent / 'src').is_dir() else Path(getattr(sys, '_MEIPASS', HERE.parent))
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from platform_compat import atomic_replace_with_retry, default_base_dir


def _init_stdio_and_tls(log_dir: Path):
    """在 --windowed 无控制台模式下安全接管空标准流并配置 UTF-8 与 CA 证书路径。"""
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / 'launcher.log'
    except Exception:
        log_file = None

    for stream_name in ('stdout', 'stderr'):
        stream = getattr(sys, stream_name, None)
        if stream is None:
            try:
                target = str(log_file) if log_file is not None else os.devnull
                fh = open(target, 'a', encoding='utf-8', errors='backslashreplace')
                setattr(sys, stream_name, fh)
            except Exception:
                try:
                    setattr(sys, stream_name, open(os.devnull, 'w', encoding='utf-8'))
                except Exception:
                    pass
        elif hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(encoding='utf-8', errors='backslashreplace')
            except Exception:
                pass

    if not os.environ.get('SSL_CERT_FILE'):
        try:
            import certifi
            ca_path = certifi.where()
            if ca_path and os.path.isfile(ca_path):
                os.environ['SSL_CERT_FILE'] = ca_path
        except Exception:
            pass


def _show_error_dialog(title: str, message: str):
    """Windows 窗口化模式下发生启动失败时弹出原生提示框，避免静默闪退。"""
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.user32.MessageBoxW(0, str(message), str(title), 0x10)
    except Exception:
        pass


def _write_json_atomic(path: Path, payload: dict):
    """使用唯一临时文件原子写入 JSON，并在 Windows 瞬时共享冲突时重试，避免并发启动互相覆盖。"""
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp')
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        atomic_replace_with_retry(tmp, path)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        raise


def _create_json_if_missing(path: Path, payload: dict):
    """排他创建初始配置文件，若并发实例已抢先创建则静默保留对方配置。"""
    try:
        with open(path, 'x', encoding='utf-8') as fh:
            fh.write(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
        return True
    except FileExistsError:
        return False


def find_edge_executable():
    """查找 Windows 上预装的 Microsoft Edge，用于原生 App 窗口化运行。"""
    candidates = [
        Path(os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe',
        Path(os.environ.get('PROGRAMFILES', r'C:\Program Files')) / 'Microsoft/Edge/Application/msedge.exe',
        Path(os.environ.get('LOCALAPPDATA', '')) / 'Microsoft/Edge/Application/msedge.exe',
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which('msedge')


class _NoProbeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _probe_existing_instance(private: Path):
    """检查是否已有正在运行的本机 CampusKeep 实例，若有则返回可直达的回环 URL。"""
    rt_path = private / 'logs' / 'runtime.json'
    if not rt_path.is_file():
        return None
    try:
        info = json.loads(rt_path.read_text(encoding='utf-8'))
        port = int(info.get('port') or 0)
        if not (1 <= port <= 65535):
            return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoProbeRedirect())
        identity_url = f'http://127.0.0.1:{port}/api/identity'
        with opener.open(identity_url, timeout=1.2) as resp:
            if resp.status != 200 or resp.geturl() != identity_url:
                return None
            identity = json.load(resp)
            root_identity = hashlib.sha256(str((private / 'data').resolve()).encode()).hexdigest()
            config_identity = hashlib.sha256(str((private / 'config.json').resolve()).encode()).hexdigest()
            if (identity.get('application') == 'CampusKeep' and identity.get('protocol') == 1
                    and identity.get('root_identity') == root_identity
                    and identity.get('config_identity') == config_identity
                    and identity.get('no_background') is True):
                return f'http://127.0.0.1:{port}/#due'
    except Exception:
        return None
    return None


def ensure_workspace(base_dir: Path, demo: bool = False):
    """初始化 Windows 本地工作区与最小可用 config.json，不覆写用户已有数据。"""
    private = base_dir / ('demo-private' if demo else '')
    data = private / 'data'
    recordings = private / 'recordings'
    logs = private / 'logs'
    for folder in (private, data, recordings, logs):
        folder.mkdir(parents=True, exist_ok=True)
    cfg_path = private / 'config.json'
    if not cfg_path.is_file():
        cfg = {
            'canvas_url': 'https://canvas.example.invalid',
            'data_root': str(data),
            'recordings_root': str(recordings),
            'timezone': 'local',
            'cloud_adapter': {'type': 'disabled'},
            'app_channel': 'stable',
            'rc_offline': True,
            'rc2_desktop': False,
            'rc4': True,
            'rc41': True,
            'rc5': True,
            'rc52': True,
            'rc53': True,
            'rc531': True,
            'demo_semester': bool(demo),
        }
        _create_json_if_missing(cfg_path, cfg)
        ch_marker = private / 'channel.json'
        if not ch_marker.is_file():
            _create_json_if_missing(ch_marker, {'version': 1, 'channel': 'stable'})
    elif not demo:
        # 自动修复早期 Windows 版本写出的空 canvas_url + rc2_desktop=True 锁定态，避免用户无法配置 Canvas
        try:
            existing = json.loads(cfg_path.read_text(encoding='utf-8'))
            if isinstance(existing, dict) and not (existing.get('canvas_url') or '').strip():
                existing['canvas_url'] = 'https://canvas.example.invalid'
                existing['rc2_desktop'] = False
                _write_json_atomic(cfg_path, existing)
        except Exception:
            pass
    os.environ['CAMPUSKEEP_CONFIG'] = str(cfg_path)
    from settings import load_config
    config = load_config()
    # DesktopSync binds config.json to data's parent; do not silently open a
    # second, empty database when an existing config points elsewhere.
    if Path(config['data_root']).resolve() != data.resolve():
        raise ValueError('data_root must be <base-dir>/data; select the matching workspace with --base-dir')
    recordings = Path(config['recordings_root'])
    if demo and not (data / 'history.sqlite3').is_file():
        from tools.build_demo import seed
        seed(data)
    return cfg_path, data, recordings


def pick_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _set_app_user_model_id():
    """注册独立 Windows AppUserModelID，确保任务栏独立分组与独立原生应用图标/通知身份。"""
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('io.github.537lab.campuskeep.app')
    except Exception:
        pass


def _focus_existing_window(title: str = 'CampusKeep') -> bool:
    """重复双击时直接唤起已打开的 CampusKeep 原生独立窗口，无需重新打开浏览器。"""
    if sys.platform != 'win32':
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, str(title))
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


class _NativeWindowBridge:
    """向原生桌面窗口暴露最小受控桥接，仅允许用默认浏览器打开外部 http/https 链接。"""

    def open_external(self, url: str) -> bool:
        text = str(url or '').strip()
        if not text.startswith(('https://', 'http://')):
            return False
        try:
            return bool(webbrowser.open(text))
        except Exception:
            return False


def _find_window_icon() -> Optional[str]:
    for cand in (HERE / 'CampusKeep.ico', ROOT / 'windows' / 'CampusKeep.ico', ROOT / 'CampusKeep.ico'):
        if cand.is_file():
            return str(cand)
    return None


def _ensure_webview2_loopback_bypass():
    """确保 WebView2 始终直连本地回环地址，剔除 <-loopback> 反向规则并合并已有代理绕过配置。"""
    import shlex
    existing = (os.environ.get('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS') or '').strip()
    tokens = []
    if existing:
        try:
            tokens = shlex.split(existing, posix=False)
        except ValueError:
            tokens = existing.split()
    kept = []
    bypass_items = []
    for tok in tokens:
        low = tok.lower()
        if low.startswith('--proxy-bypass-list='):
            val = tok.split('=', 1)[1].strip().strip('"').strip("'")
            for part in val.replace(',', ';').split(';'):
                p = part.strip()
                if p and p.lower() != '<-loopback>':
                    bypass_items.append(p)
        else:
            kept.append(tok)
    for must in ('127.0.0.1', 'localhost', '[::1]'):
        if all(x.lower() != must for x in bypass_items):
            bypass_items.append(must)
    kept.append('--proxy-bypass-list=' + ';'.join(bypass_items))
    os.environ['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = ' '.join(kept)


def _windows_prefers_dark_mode() -> bool:
    """只读 Windows 当前用户的系统主题设置；任何读取异常都安全回退浅色。"""
    if sys.platform != 'win32':
        return False
    try:
        import winreg
        key_path = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, 'AppsUseLightTheme')
        return type(value) is int and value == 0
    except Exception:
        return False


def _apply_dark_title_bar(window):
    """尽力同步 WebView2 原生窗口标题栏外观；DWM 不可用时不影响启动。"""
    if sys.platform != 'win32':
        return
    try:
        native = getattr(window, 'native', None)
        handle = getattr(native, 'Handle', None)
        if not handle:
            return
        hwnd = ctypes.c_void_p(int(handle))
        enabled = ctypes.c_int(1)
        dwm = ctypes.windll.dwmapi
        for attribute in (20, 19):  # Windows 11 属性，兼容旧版 Windows 10 属性。
            result = dwm.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(enabled), ctypes.sizeof(enabled))
            if result == 0:
                return
    except Exception:
        pass


def _run_native_window(url: str, storage_dir: Path) -> bool:
    """使用 Windows 系统内置 WebView2 运行时创建真正的独立原生桌面应用窗口（不依赖外部 Edge 浏览器进程）。"""
    _ensure_webview2_loopback_bypass()
    try:
        import webview
    except Exception as exc:
        print(f'[CampusKeep native_window_unavailable] {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        return False
    try:
        storage_dir.mkdir(parents=True, exist_ok=True)
        if isinstance(getattr(webview, 'settings', None), dict):
            webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = True
            webview.settings['ALLOW_DOWNLOADS'] = True
        dark_mode = _windows_prefers_dark_mode()
        window = webview.create_window(
            'CampusKeep',
            url=url,
            js_api=_NativeWindowBridge(),
            width=1280,
            height=840,
            min_size=(960, 620),
            resizable=True,
            focus=True,
            text_select=True,
            zoomable=True,
            background_color='#111317' if dark_mode else '#F7F8FA',
        )
        if dark_mode:
            try:
                window.events.shown += lambda: _apply_dark_title_bar(window)
            except Exception:
                pass
        icon_path = _find_window_icon()
        start_kwargs = {
            'gui': 'edgechromium',
            'private_mode': False,
            'storage_path': str(storage_dir),
        }
        if icon_path:
            start_kwargs['icon'] = icon_path
        webview.start(**start_kwargs)
        return True
    except Exception as exc:
        print(f'[CampusKeep native_window_fallback] {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        return False


def launch_ui(url: str, profile_dir: Path):
    """兜底浏览器模式（仅当极少数精简版 Windows 缺失 WebView2 Runtime 时触发）。"""
    edge = find_edge_executable()
    if edge:
        try:
            profile_dir.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen([
                edge,
                f'--app={url}',
                f'--user-data-dir={profile_dir}',
                '--proxy-bypass-list=127.0.0.1;localhost',
                '--disable-features=msEdgeStartupBoost',
                '--no-first-run',
                '--no-default-browser-check',
            ])
            return proc, True
        except Exception:
            pass
    try:
        opened = bool(webbrowser.open(url))
        if opened:
            return None, True
    except Exception:
        pass
    _show_error_dialog(
        'CampusKeep 无法自动打开浏览器',
        f'本地服务已启动，请手动复制以下地址到浏览器中打开：\n\n{url}',
    )
    return None, False


def _resolve_windows_base_dir(cli_base_dir=None):
    """解析 Windows 数据工作区根目录：--base-dir > CAMPUSKEEP_BASE_DIR > 界面保存的 storage-location.json > 安装目录同级 campuskeep-base-dir.txt > 默认 %LOCALAPPDATA%\\CampusKeep。"""
    raw = (cli_base_dir or '').strip()
    source = 'cli'
    if not raw:
        raw = (os.environ.get('CAMPUSKEEP_BASE_DIR') or '').strip()
        source = 'env'
    if not raw:
        try:
            from storage_location import read_saved_custom_base_dir
            saved = read_saved_custom_base_dir()
            if saved is not None:
                raw = str(saved)
                source = 'storage_json'
        except Exception:
            pass
    if not raw:
        # 支持程序放在 D:\Application\CampusKeep、数据目录指向外接 E:\CampusKeep 的便携部署方式
        exe_dir = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else HERE.parent
        hint_file = exe_dir / 'campuskeep-base-dir.txt'
        if hint_file.is_file():
            try:
                for line in hint_file.read_text(encoding='utf-8-sig').splitlines():
                    text = line.strip()
                    if text and not text.startswith('#'):
                        raw = text
                        source = 'pointer_file'
                        break
            except OSError:
                pass
    if raw:
        raw_path = Path(raw).expanduser()
        if not raw_path.is_absolute():
            if source == 'pointer_file':
                exe_dir = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else HERE.parent
                raw_path = exe_dir / raw_path
            else:
                raw_path = Path.cwd() / raw_path
        target = Path(os.path.abspath(str(raw_path)))
        anchor = Path(target.anchor) if target.anchor else None
        if anchor is not None and not anchor.exists():
            raise RuntimeError(f'external_drive_missing:{target}')
        os.environ['CAMPUSKEEP_BASE_DIR'] = str(target)
        return target, True
    return default_base_dir('CampusKeep'), False


def main(argv=None):
    parser = argparse.ArgumentParser(description='CampusKeep Windows Desktop Launcher')
    parser.add_argument('--demo', action='store_true', help='启动离线合成演示学期')
    parser.add_argument('--port', type=int, default=0, help='指定本地回环端口（默认自动分配）')
    parser.add_argument('--no-browser', action='store_true', help='仅启动服务，不弹出界面')
    parser.add_argument('--base-dir', default='', help='自定义数据与课件存储根目录（例如 E:\\CampusKeep）')
    args = parser.parse_args(argv)

    _set_app_user_model_id()
    try:
        base, custom_base = _resolve_windows_base_dir(args.base_dir)
    except RuntimeError as exc:
        if str(exc).startswith('external_drive_missing:'):
            missing_dir = str(exc).split(':', 1)[1]
            _show_error_dialog(
                'CampusKeep 未检测到数据盘',
                f'当前配置的数据目录不可用：\n{missing_dir}\n\n请先插好外接硬盘（确认盘符一致）后再重新打开 CampusKeep。',
            )
            return
        raise
    _init_stdio_and_tls(base)

    # 原生 WebView2 缓存与回退 profile 保持在系统 SSD 本地目录，避免拖慢外接机械硬盘且跨重启秒开
    local_app = os.environ.get('LOCALAPPDATA') or os.environ.get('APPDATA')
    local_cache_root = (Path(local_app) / 'CampusKeep') if local_app else base
    webview_storage_dir = local_cache_root / 'webview2-data'
    edge_profile_dir = local_cache_root / 'edge-app-profile'

    private = base / ('demo-private' if args.demo else '')
    if not args.no_browser and not args.port:
        existing_url = _probe_existing_instance(private)
        if existing_url:
            if not _focus_existing_window('CampusKeep'):
                launch_ui(existing_url, edge_profile_dir)
            return

    cfg_path, data, recordings = ensure_workspace(base, demo=args.demo)
    private = cfg_path.parent

    import workbench_server
    from rc_runtime import configure

    try:
        lease = workbench_server.writer_lease(data)
        lease.__enter__()
    except RuntimeError as exc:
        if 'workbench_writer_already_running' in str(exc):
            existing_url = _probe_existing_instance(private)
            if existing_url and not args.no_browser:
                if not _focus_existing_window('CampusKeep'):
                    launch_ui(existing_url, edge_profile_dir)
                return
            _show_error_dialog(
                'CampusKeep 已在运行',
                '检测到另一个 CampusKeep 实例正在运行。\n请先关闭已打开的 CampusKeep 窗口后再试。',
            )
            return
        raise

    server = None
    server_started = False
    wb = None
    try:
        workbench_server.OFFLINE_RC = True
        wb = workbench_server.Workbench(data, recordings, Path(sys.executable))
        configure(wb)

        last_activity = [time.monotonic()]
        ever_connected = [False]
        base_handler = workbench_server.Handler

        class ActivityTrackingHandler(base_handler):
            def do_GET(self):
                last_activity[0] = time.monotonic()
                ever_connected[0] = True
                return super().do_GET()

            def do_POST(self):
                last_activity[0] = time.monotonic()
                ever_connected[0] = True
                return super().do_POST()

            def log_message(self, format, *fmt_args):
                # 防止 --windowed 模式下写 stderr 异常
                try:
                    if sys.stderr is not None:
                        super().log_message(format, *fmt_args)
                except Exception:
                    pass

        # 直接绑定 ('127.0.0.1', 0) 让内核原子分配可用端口，彻底消除先探测再释放重绑定的竞态
        server = http.server.ThreadingHTTPServer(('127.0.0.1', args.port or 0), ActivityTrackingHandler)
        # server_close must drain accepted saves before the writer lease is
        # released or the windowed process exits.
        server.daemon_threads = False
        port = server.server_port
        server.wb = wb
        server.no_background = True
        _write_json_atomic(private / 'logs' / 'runtime.json', {'pid': os.getpid(), 'port': port})

        if not args.demo and getattr(wb, 'daily_driver', None):
            threading.Thread(target=wb.daily_driver.run, daemon=True, name='campuskeep-win-automation').start()
        url = f'http://127.0.0.1:{port}/#due'
        print(json.dumps({'ok': True, 'url': url, 'data_root': str(data), 'demo': args.demo}, ensure_ascii=True), flush=True)

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        server_started = True

        if args.no_browser:
            thread.join()
        else:
            # 优先启动真正的原生独立桌面窗口（WebView2），窗口生命周期即服务生命周期，彻底摆脱外部浏览器依赖。
            # 仅在极少数缺失 WebView2 Runtime 的精简系统上回退浏览器 + 心跳保活模式。
            native_ok = _run_native_window(url, webview_storage_dir)
            if not native_ok:
                proc, _ = launch_ui(url, edge_profile_dir)
                if proc is not None:
                    proc.wait()
                while thread.is_alive():
                    time.sleep(2.0)
                    idle_limit = 90.0 if ever_connected[0] else 180.0
                    if time.monotonic() - last_activity[0] > idle_limit:
                        break
    except KeyboardInterrupt:
        pass
    finally:
        if wb is not None:
            wb.closed = True
            if getattr(wb, 'briefs', None) is not None:
                wb.briefs.closed = True
        if server is not None:
            if server_started:
                try:
                    server.shutdown()
                except Exception:
                    pass
            try:
                server.server_close()
            except Exception:
                pass
        try:
            rt_path = private / 'logs' / 'runtime.json'
            if rt_path.is_file():
                rt_path.unlink()
        except Exception:
            pass
        lease.__exit__(None, None, None)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        import traceback
        err_log = None
        try:
            err_dir = default_base_dir('CampusKeep')
            err_dir.mkdir(parents=True, exist_ok=True)
            err_log = err_dir / 'launcher-error.log'
            err_log.write_text(traceback.format_exc(), encoding='utf-8')
        except Exception:
            pass
        hint = f'\n\n详细日志：{err_log}' if err_log else ''
        _show_error_dialog('CampusKeep 启动失败', f'启动过程中遇到错误：{exc}{hint}')
        raise
