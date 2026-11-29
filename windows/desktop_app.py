#!/usr/bin/env python3
"""CampusKeep Windows 桌面应用启动器。

支持两种模式：
1. 默认工作区模式：数据保存在 %LOCALAPPDATA%\\CampusKeep，自动初始化配置、启动本地安全回环服务，并用 Edge App 模式（无地址栏原生窗口）或默认浏览器打开。
2. 合成演示模式（--demo）：在独立子目录构建 3 门课、20 个作业的离线演示学期，零配置即可体验 CampusKeep 6.0 全部功能。
"""
import argparse
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent if (HERE.parent / 'src').is_dir() else Path(getattr(sys, '_MEIPASS', HERE.parent))
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from platform_compat import default_base_dir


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
    which = shutil.which('msedge')
    return which


def ensure_workspace(base_dir: Path, demo: bool = False):
    """初始化 Windows 本地工作区与最小可用 config.json，不覆写用户已有数据。"""
    private = base_dir / ('demo-private' if demo else '')
    data = private / 'data'
    recordings = private / 'recordings'
    for folder in (private, data, recordings):
        folder.mkdir(parents=True, exist_ok=True)
    cfg_path = private / 'config.json'
    if not cfg_path.is_file():
        cfg = {
            'canvas_url': 'https://canvas.example.invalid',
            'data_root': str(data),
            'recordings_root': str(recordings),
            'timezone': 'Asia/Shanghai',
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
        tmp_cfg = private / '.config.json.tmp'
        tmp_cfg.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(tmp_cfg, cfg_path)
        ch_marker = private / 'channel.json'
        if not ch_marker.is_file():
            ch_marker.write_text(json.dumps({'version': 1, 'channel': 'stable'}) + '\n', encoding='utf-8')
    elif not demo:
        # 自动修复早期 Windows 版本写出的空 canvas_url + rc2_desktop=True 锁定态，避免用户无法配置 Canvas
        try:
            existing = json.loads(cfg_path.read_text(encoding='utf-8'))
            if isinstance(existing, dict) and not (existing.get('canvas_url') or '').strip():
                existing['canvas_url'] = 'https://canvas.example.invalid'
                existing['rc2_desktop'] = False
                tmp_cfg = private / '.config.json.tmp'
                tmp_cfg.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                os.replace(tmp_cfg, cfg_path)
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
    """优先使用 Microsoft Edge --app 模式启动独立桌面窗口，不可用时回退默认浏览器。"""
    edge = find_edge_executable()
    if edge:
        profile_dir.mkdir(parents=True, exist_ok=True)
        return subprocess.Popen([
            edge,
            f'--app={url}',
            f'--user-data-dir={profile_dir}',
            '--no-first-run',
            '--no-default-browser-check',
        ])
    webbrowser.open(url)
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description='CampusKeep Windows Desktop Launcher')
    parser.add_argument('--demo', action='store_true', help='启动离线合成演示学期')
    parser.add_argument('--port', type=int, default=0, help='指定本地回环端口（默认自动分配）')
    parser.add_argument('--no-browser', action='store_true', help='仅启动服务，不弹出界面')
    args = parser.parse_args(argv)

    base = default_base_dir('CampusKeep')
    _, data, recordings = ensure_workspace(base, demo=args.demo)

    import workbench_server
    from rc_runtime import configure

    with workbench_server.writer_lease(data):
        workbench_server.OFFLINE_RC = True
        wb = workbench_server.Workbench(data, recordings, Path(sys.executable))
        configure(wb)

        # 直接绑定 ('127.0.0.1', 0) 让内核原子分配可用端口，彻底消除先探测再释放重绑定的竞态
        server = http.server.ThreadingHTTPServer(('127.0.0.1', args.port or 0), workbench_server.Handler)
        port = server.server_port
        server.wb = wb
        server.no_background = True
        if not args.demo and getattr(wb, 'daily_driver', None):
            threading.Thread(target=wb.daily_driver.run, daemon=True, name='campuskeep-win-automation').start()
        url = f'http://127.0.0.1:{port}/#due'
        print(json.dumps({'ok': True, 'url': url, 'data_root': str(data), 'demo': args.demo}, ensure_ascii=False), flush=True)

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        proc = None if args.no_browser else launch_ui(url, base / 'edge-app-profile')
        try:
            if proc is not None:
                proc.wait()
            elif args.no_browser:
                thread.join()
            else:
                # 回退默认浏览器时，避免 --windowed 永久挂起，提示并等待用户退出信号或定时心跳
                thread.join()
        except KeyboardInterrupt:
            pass
        finally:
            wb.closed = True
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        import traceback
        try:
            err_dir = default_base_dir('CampusKeep')
            err_dir.mkdir(parents=True, exist_ok=True)
            (err_dir / 'launcher-error.log').write_text(traceback.format_exc(), encoding='utf-8')
        except Exception:
            pass
        raise
