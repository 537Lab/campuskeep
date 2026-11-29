#!/usr/bin/env python3
"""CampusKeep Windows 桌面应用启动器。

支持两种模式：
1. 默认工作区模式：数据保存在 %LOCALAPPDATA%\\CampusKeep，自动初始化配置、启动本地安全回环服务，并用 Edge App 模式（无地址栏原生窗口）或默认浏览器打开。
2. 合成演示模式（--demo）：在独立子目录构建 3 门课、20 个作业的离线演示学期，零配置即可体验 CampusKeep 6.0 全部功能。
"""
import argparse
import ctypes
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
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{port}/api/state', timeout=1.2) as resp:
            if resp.status == 200:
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
    if demo and not (data / 'history.sqlite3').is_file():
        from tools.build_demo import seed
        seed(data)
    return cfg_path, data, recordings


def pick_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def launch_ui(url: str, profile_dir: Path):
    """优先使用 Microsoft Edge --app 模式启动独立桌面窗口，失败时优雅回退默认浏览器。"""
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


def main(argv=None):
    parser = argparse.ArgumentParser(description='CampusKeep Windows Desktop Launcher')
    parser.add_argument('--demo', action='store_true', help='启动离线合成演示学期')
    parser.add_argument('--port', type=int, default=0, help='指定本地回环端口（默认自动分配）')
    parser.add_argument('--no-browser', action='store_true', help='仅启动服务，不弹出界面')
    args = parser.parse_args(argv)

    base = default_base_dir('CampusKeep')
    _init_stdio_and_tls(base)

    private = base / ('demo-private' if args.demo else '')
    if not args.no_browser and not args.port:
        existing_url = _probe_existing_instance(private)
        if existing_url:
            launch_ui(existing_url, base / 'edge-app-profile')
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
                launch_ui(existing_url, base / 'edge-app-profile')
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
        base_handler = workbench_server.Handler

        class ActivityTrackingHandler(base_handler):
            def do_GET(self):
                last_activity[0] = time.monotonic()
                return super().do_GET()

            def do_POST(self):
                last_activity[0] = time.monotonic()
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
            launched_at = time.monotonic()
            proc, _ = launch_ui(url, base / 'edge-app-profile')
            if proc is not None:
                proc.wait()
                elapsed = time.monotonic() - launched_at
                # 若 Edge 在 6 秒内极速退出，说明它把窗口转交给了已有 Edge 进程，此时绝不能误杀本地服务！
                # 转为活动会话宽限监控：持续服务直到页面关闭后超过 5 分钟无任何请求再优雅退出释放锁。
                if elapsed < 6.0:
                    while thread.is_alive():
                        time.sleep(2.0)
                        if time.monotonic() - last_activity[0] > 300.0:
                            break
            else:
                # 回退默认浏览器时，按活动心跳宽限期管理生命周期，避免关闭网页后后台进程与锁永久滞留
                while thread.is_alive():
                    time.sleep(2.0)
                    if time.monotonic() - last_activity[0] > 300.0:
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
