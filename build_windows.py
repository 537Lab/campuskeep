#!/usr/bin/env python3
"""构建 CampusKeep Windows 独立可执行版本（需在 Windows 下配合 PyInstaller 运行）。"""
import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def build(output_dir: Path):
    if sys.platform != 'win32':
        raise RuntimeError('build_windows_requires_windows_host')
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir = output_dir / 'pyinstaller-work'
    dist_dir = output_dir / 'pyinstaller-dist'
    for d in (work_dir, dist_dir):
        if d.exists():
            shutil.rmtree(d)

    src_modules = sorted(
        p.stem for p in (ROOT / 'src').glob('*.py')
        if not p.stem.startswith('c2_')
    )
    hidden_modules = sorted(set(src_modules + ['c1_live', 'c1_redirects', 'c1_preflight', 'certifi', 'tools', 'tools.build_demo']))
    hidden_args = []
    for mod in hidden_modules:
        hidden_args.extend(['--hidden-import', mod])

    sep = ';'
    icon_path = ROOT / 'windows' / 'CampusKeep.ico'
    icon_args = ['--icon', str(icon_path)] if icon_path.is_file() else []
    import importlib.util
    for req_pkg in ('tzdata', 'webview'):
        if importlib.util.find_spec(req_pkg) is None:
            raise RuntimeError(f'build_windows_requires_{req_pkg}_package')
    tzdata_args = ['--collect-data', 'tzdata', '--hidden-import', 'tzdata']
    webview_args = [
        '--collect-all', 'webview',
        '--collect-all', 'pythonnet',
        '--collect-all', 'clr_loader',
    ]
    ico_data_args = ['--add-data', f'{icon_path}{sep}windows'] if icon_path.is_file() else []
    cmd = [
        sys.executable, '-m', 'PyInstaller',
        '--noconfirm', '--clean', '--windowed',
        '--name', 'CampusKeep',
        *icon_args,
        '--paths', str(ROOT / 'src'),
        '--paths', str(ROOT),
        '--collect-data', 'certifi',
        *tzdata_args,
        *webview_args,
        *ico_data_args,
        '--add-data', f'{ROOT / "src" / "web"}{sep}src/web',
        '--add-data', f'{ROOT / "src" / "desktop_demo.json"}{sep}.',
        '--add-data', f'{ROOT / "tools" / "__init__.py"}{sep}tools',
        '--add-data', f'{ROOT / "tools" / "build_demo.py"}{sep}tools',
        *hidden_args,
        '--workpath', str(work_dir),
        '--distpath', str(dist_dir),
        str(ROOT / 'windows' / 'desktop_app.py'),
    ]
    subprocess.run(cmd, check=True)

    bundle_dir = dist_dir / 'CampusKeep'
    if not (bundle_dir / 'CampusKeep.exe').is_file():
        raise RuntimeError('update_missing_windows_exe')
    if not (bundle_dir / '_internal').is_dir():
        raise RuntimeError('update_incomplete_windows_bundle')
    zip_path = output_dir / 'CampusKeep-Windows-x64.zip'
    with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(bundle_dir.rglob('*')):
            if file_path.is_file():
                zf.write(file_path, Path('CampusKeep') / file_path.relative_to(bundle_dir))
    print(f'Built Windows bundle: {zip_path}')
    return zip_path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'dist' / 'windows')
    args = parser.parse_args()
    build(args.output)
