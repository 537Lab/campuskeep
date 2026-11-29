"""跨平台兼容层与 Windows 桌面入口单元测试。"""
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT))

import platform_compat
from windows import desktop_app


class WindowsCompatTests(unittest.TestCase):
    def test_platform_paths_and_safe_chmod(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_local = str(Path(tmp) / 'AppDataLocal')
            with patch.object(sys, 'platform', 'win32'), patch.dict(os.environ, {'LOCALAPPDATA': fake_local}):
                self.assertTrue(platform_compat.is_windows())
                self.assertEqual(platform_compat.platform_name(), 'windows')
                self.assertEqual(
                    platform_compat.default_base_dir('CampusKeep'),
                    Path(fake_local) / 'CampusKeep',
                )
                # Windows 下 safe_chmod 应安全无异常
                f = Path(tmp) / 'sample.txt'
                f.write_text('ok', encoding='utf-8')
                platform_compat.safe_chmod(f, 0o600)

    def test_cross_platform_file_lock_and_unlock(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / 'test.lock'
            with lock_path.open('a+b') as fh:
                fh.write(b'\x00')
                fh.flush()
                platform_compat.lock_file(fh, exclusive=True, nonblocking=True)
                platform_compat.unlock_file(fh)

    def test_windows_open_and_reveal_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'notes.pdf'
            target.write_bytes(b'%PDF-1.4\n')
            with patch.object(sys, 'platform', 'win32'):
                with patch('os.startfile', create=True) as mock_start:
                    self.assertTrue(platform_compat.open_path_native(target, reveal=False))
                    mock_start.assert_called_once_with(str(target))
                with patch('subprocess.run') as mock_run:
                    mock_run.return_value.returncode = 0
                    self.assertTrue(platform_compat.open_path_native(target, reveal=True))
                    mock_run.assert_called_once()
                    self.assertTrue(mock_run.call_args[0][0][0].lower().endswith('\\explorer.exe'))

    def test_windows_desktop_demo_workspace_initialization(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve() / 'CampusKeep'
            prev_cfg = os.environ.get('CAMPUSKEEP_CONFIG')
            try:
                cfg_path, data_dir, rec_dir = desktop_app.ensure_workspace(base, demo=True)
                self.assertTrue(cfg_path.is_file())
                self.assertTrue((data_dir / 'history.sqlite3').is_file())
                self.assertTrue(rec_dir.is_dir())
                cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
                self.assertTrue(cfg['demo_semester'])
                self.assertEqual(cfg['canvas_url'], 'https://canvas.example.invalid')
            finally:
                if prev_cfg is None:
                    os.environ.pop('CAMPUSKEEP_CONFIG', None)
                else:
                    os.environ['CAMPUSKEEP_CONFIG'] = prev_cfg

    def test_app_channels_supports_win32_path(self):
        import app_channels
        with patch.dict(os.environ, {'LOCALAPPDATA': 'C:\\Users\\example\\AppData\\Local'}):
            root = app_channels.channel_root('beta', home=Path('C:\\Users\\example'), platform='win32')
            self.assertIn('Beta', str(root))

    def test_workbench_server_isolated_mode_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / 'config.json'
            cfg.write_text(json.dumps({
                'canvas_url': 'https://canvas.example.invalid',
                'data_root': str(Path(tmp) / 'data'),
                'recordings_root': str(Path(tmp) / 'recordings'),
            }), encoding='utf-8')
            env = {
                'PATH': os.environ.get('PATH', ''),
                'CAMPUSKEEP_CONFIG': str(cfg),
            }
            for key in ('SYSTEMROOT', 'HOME', 'USERPROFILE', 'LOCALAPPDATA'):
                if os.environ.get(key):
                    env[key] = os.environ[key]
            proc = subprocess.run(
                [sys.executable, '-B', '-I', str(ROOT / 'src' / 'workbench_server.py'), '--help'],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn('ModuleNotFoundError', proc.stderr)


if __name__ == '__main__':
    unittest.main()
