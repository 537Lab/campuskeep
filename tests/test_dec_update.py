"""Offline synthetic regressions for updater and package output contracts."""
from contextlib import nullcontext
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock
import urllib.error
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))
import app_updater
import build_native
import build_windows


class InlineThread:
    def __init__(self, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


class UpdateRegressions(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.updater = app_updater.AppUpdater(
            SimpleNamespace(root=self.root / 'data', lock=threading.RLock(),
                            store=SimpleNamespace(setting=lambda key, default: default)),
            nullcontext, mock.Mock())

    def archive(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('CampusKeep/CampusKeep.exe', b'synthetic executable')
            archive.writestr('CampusKeep/_internal/runtime.dll', b'synthetic runtime')
        return data.getvalue()

    def download(self, payload, *, length=None, size=0, sha=None, auto_apply=False):
        response = io.BytesIO(payload)
        response.headers = {} if length is None else {'Content-Length': str(length)}
        self.updater._update(
            status='available', available=True, latest_version='6.11.0',
            download_url=f'https://github.com/{app_updater.GITHUB_REPO}/releases/download/v6.11.0/CampusKeep-Windows-x64.zip',
            sha256=sha, total_bytes=size, install_target={
                'supported': True, 'path': str(self.root / 'installed'),
                'exe_path': str(self.root / 'installed' / 'CampusKeep.exe')})
        with mock.patch.object(app_updater.sys, 'platform', 'win32'), \
                mock.patch.object(app_updater.threading, 'Thread', InlineThread), \
                mock.patch('platform_compat.safe_proxy_handler', return_value=None), \
                mock.patch.object(app_updater.urllib.request, 'build_opener',
                                  return_value=SimpleNamespace(open=lambda *a, **k: response)):
            return self.updater.download_and_stage(auto_apply=auto_apply)

    def test_semver_prerelease_order_and_build_metadata(self):
        for latest, current, expected in [
            ('6.11.0', '6.11.0-rc.2', True),
            ('6.11.0-rc.10', '6.11.0-rc.2', True),
            ('6.11.0-rc.1', '6.11.0', False),
            ('6.11.0+build.2', '6.11.0+build.1', False),
            ('6.12.0-beta.1', '6.11.0', True),
        ]:
            with self.subTest(latest=latest, current=current):
                self.assertEqual(app_updater.is_newer_version(latest, current), expected)

    def test_malformed_remote_version_is_rejected(self):
        for version in ('prefix6.11.0', '6.11.0/../../outside', '6.11.0.1', '6.11.0-01'):
            with self.subTest(version=version), self.assertRaises(ValueError):
                app_updater.is_newer_version(version, '6.10.30')

    def mac_bundle(self, version):
        app = self.root / 'CampusKeep.app'
        for relative in ('Contents/MacOS/CampusKeep', 'Contents/Info.plist',
                         'Contents/Resources/ServiceManifest.json',
                         'Contents/Resources/PythonRuntime.json',
                         'Contents/Resources/python/bin/python3.13',
                         'Contents/Resources/service/workbench_server.py'):
            path = app / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('synthetic')
        (app / 'Contents/Resources/BuildInfo.json').write_text(json.dumps({'version': version}))
        return app

    def test_macos_rejects_same_core_wrong_prerelease(self):
        self.mac_bundle('6.11.0-rc.1')
        with self.assertRaisesRegex(RuntimeError, 'update_version_mismatch'):
            app_updater.validate_staged_macos_app(self.root, '6.11.0')

    def test_macos_required_file_cannot_be_directory(self):
        app = self.mac_bundle('6.11.0')
        path = app / 'Contents/Resources/service/workbench_server.py'
        path.unlink()
        path.mkdir()
        with self.assertRaisesRegex(RuntimeError, 'update_incomplete_bundle'):
            app_updater.validate_staged_macos_app(self.root, '6.11.0')

    def test_download_length_mismatch_rejected_even_with_valid_zip(self):
        data = self.archive()
        for length, size in ((len(data) + 1, 0), (None, len(data) + 1),
                             (len(data), len(data) + 1)):
            with self.subTest(length=length, size=size):
                result = self.download(data, length=length, size=size)
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(result['message'], 'update_download_size_mismatch')
                self.assertIsNone(self.updater._staged)

    def test_checksum_mismatch_cleans_only_download_stage(self):
        marker = self.root / 'user-note.txt'
        marker.write_text('preserve')
        result = self.download(self.archive(), sha='0' * 64)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['message'], 'update_checksum_mismatch')
        self.assertEqual(marker.read_text(), 'preserve')
        self.assertEqual(list((self.root / 'tmp').iterdir()), [])

    def test_helper_launch_failure_keeps_ready_stage_for_retry(self):
        with mock.patch.object(app_updater.subprocess, 'Popen', side_effect=OSError('synthetic launch failure')):
            result = self.download(self.archive(), auto_apply=True)
        self.assertEqual(result['status'], 'failed')
        self.assertIsNotNone(self.updater._staged)
        self.assertTrue(Path(self.updater._staged['staged_path']).is_dir())
        with mock.patch.object(app_updater.sys, 'platform', 'win32'), \
                mock.patch.object(app_updater.subprocess, 'Popen') as launch:
            self.updater.apply_staged()
        self.assertEqual(launch.call_count, 1)

    def test_advertised_checksums_failure_is_not_silently_optional(self):
        asset = 'CampusKeep-Windows-x64.zip'
        base = f'https://github.com/{app_updater.GITHUB_REPO}/releases/download/v6.11.0/'
        metadata = {'tag_name': 'v6.11.0', 'assets': [
            {'name': asset, 'size': 123, 'browser_download_url': base + asset},
            {'name': 'SHA256SUMS.txt', 'browser_download_url': base + 'SHA256SUMS.txt'}]}
        for checksum in (OSError('synthetic checksum outage'), b'not a checksum',
                         ('a' * 64 + '  other.zip').encode()):
            with self.subTest(checksum=str(checksum)):
                opener = mock.Mock()
                opener.open.side_effect = [io.BytesIO(json.dumps(metadata).encode()),
                                          checksum if isinstance(checksum, Exception) else io.BytesIO(checksum)]
                with mock.patch.object(app_updater.sys, 'platform', 'win32'), \
                        mock.patch('platform_compat.safe_proxy_handler', return_value=None), \
                        mock.patch.object(app_updater.urllib.request, 'build_opener', return_value=opener):
                    with self.assertRaises((OSError, RuntimeError)):
                        self.updater._fetch_latest_release()

    def test_redirect_checksum_failure_is_not_silently_optional(self):
        response = io.BytesIO()
        response.geturl = lambda: f'https://github.com/{app_updater.GITHUB_REPO}/releases/tag/v6.11.0'
        opener = mock.Mock()
        opener.open.side_effect = [response, OSError('synthetic checksum outage')]
        with mock.patch.object(app_updater.sys, 'platform', 'win32'), \
                mock.patch('platform_compat.safe_proxy_handler', return_value=None), \
                mock.patch.object(app_updater.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaises(OSError):
                self.updater._fetch_latest_release_via_redirect()

    def test_redirect_explicit_missing_checksum_remains_optional(self):
        response = io.BytesIO()
        response.geturl = lambda: f'https://github.com/{app_updater.GITHUB_REPO}/releases/tag/v6.11.0'
        opener = mock.Mock()
        missing = urllib.error.HTTPError('https://github.com/synthetic-checksum', 404, 'Not Found', {}, None)
        self.addCleanup(missing.close)
        opener.open.side_effect = [response, missing]
        with mock.patch.object(app_updater.sys, 'platform', 'win32'), \
                mock.patch('platform_compat.safe_proxy_handler', return_value=None), \
                mock.patch.object(app_updater.urllib.request, 'build_opener', return_value=opener):
            release = self.updater._fetch_latest_release_via_redirect()
        self.assertIsNone(release['sha256'])
        self.assertEqual(release['latest_version'], '6.11.0')

    def test_valid_download_and_hash_become_ready(self):
        data = self.archive()
        result = self.download(data, length=len(data), size=len(data), sha=hashlib.sha256(data).hexdigest())
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(Path(self.updater._staged['staged_path'], 'CampusKeep.exe').read_bytes(), b'synthetic executable')

    def test_same_second_retry_cannot_mix_previous_archive_files(self):
        with mock.patch.object(app_updater.time, 'time', return_value=1800000000):
            self.assertEqual(self.download(self.archive())['status'], 'ready')
            first_stage = Path(self.updater._staged['staged_path'])
            incomplete = io.BytesIO()
            with zipfile.ZipFile(incomplete, 'w') as archive:
                archive.writestr('CampusKeep/_internal/other.dll', b'incomplete second package')
            result = self.download(incomplete.getvalue())
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['message'], 'update_missing_windows_exe')
        self.assertEqual((first_stage / 'CampusKeep.exe').read_bytes(), b'synthetic executable')
        self.assertFalse((first_stage / '_internal/other.dll').exists())

    def test_windows_packager_rejects_missing_pyinstaller_output(self):
        with mock.patch.object(build_windows.sys, 'platform', 'win32'), \
                mock.patch('importlib.util.find_spec', return_value=object()), \
                mock.patch.object(build_windows.subprocess, 'run'):
            with self.assertRaisesRegex(RuntimeError, 'update_missing_windows_exe'):
                build_windows.build(self.root / 'output')
        self.assertFalse((self.root / 'output/CampusKeep-Windows-x64.zip').exists())

    def test_windows_packaging_matches_updater_asset_and_layout(self):
        def pyinstaller(command, **kwargs):
            bundle = Path(command[command.index('--distpath') + 1]) / 'CampusKeep'
            (bundle / '_internal').mkdir(parents=True)
            (bundle / 'CampusKeep.exe').write_bytes(b'exe')
            (bundle / '_internal/runtime.dll').write_bytes(b'runtime')
        with mock.patch.object(build_windows.sys, 'platform', 'win32'), \
                mock.patch('importlib.util.find_spec', return_value=object()), \
                mock.patch.object(build_windows.subprocess, 'run', side_effect=pyinstaller):
            archive = build_windows.build(self.root / 'output')
            self.assertEqual(archive.name, app_updater.expected_asset_name())
        extracted = app_updater._safe_extract_zip(archive, self.root / 'unpacked')
        staged = app_updater.validate_staged_windows_dir(extracted)
        self.assertEqual((staged / 'CampusKeep.exe').read_bytes(), b'exe')
        self.assertEqual((staged / '_internal/runtime.dll').read_bytes(), b'runtime')

    def run_mac_apply(self, failure=None):
        target = self.root / 'installed/CampusKeep.app'
        staged = self.root / 'stage/CampusKeep.app'
        target.mkdir(parents=True)
        staged.mkdir(parents=True)
        (target / 'version.txt').write_text('old')
        (staged / 'version.txt').write_text('new')
        opened = self.root / 'opened.txt'
        commands = {
            'ditto': '#!/bin/sh\n' + ('exit 1\n' if failure == 'copy' else 'cp -R "$1" "$2"\n'),
            'open': """#!/bin/sh
printf '%s\n' "$(cat "$2/version.txt")" >> """ + str(opened) + '\n'
                    + ('[ "$(cat "$2/version.txt")" = old ]\n' if failure == 'launch' else 'exit 0\n'),
            'pkill': '#!/bin/sh\nexit 0\n',
            'xattr': '#!/bin/sh\nexit 0\n',
        }
        script = app_updater.build_macos_apply_script(target, staged, 0, 0, staged.parent)
        for name, contents in commands.items():
            command = self.root / name
            command.write_text(contents)
            command.chmod(0o700)
            script = script.replace('/usr/bin/' + name, str(command))
        if failure == 'backup':
            # Only the target-to-backup rename fails; the real target remains intact.
            script = script.replace('if ! mv "$TARGET" "$BACKUP"; then', 'if ! false; then')
        path = self.root / 'apply.sh'
        path.write_text(script)
        result = subprocess.run(['/bin/sh', str(path)], capture_output=True, text=True, timeout=8)
        return result, target, staged, opened

    def test_mac_copy_failure_reopens_untouched_old_app(self):
        result, target, staged, opened = self.run_mac_apply('copy')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual((target / 'version.txt').read_text(), 'old')
        self.assertTrue(staged.is_dir())
        self.assertTrue(opened.exists(), 'stopped old application must be relaunched')
        self.assertEqual(opened.read_text().splitlines(), ['old'])

    def test_mac_backup_move_failure_reopens_untouched_old_app(self):
        result, target, staged, opened = self.run_mac_apply('backup')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual((target / 'version.txt').read_text(), 'old')
        self.assertTrue(staged.is_dir())
        self.assertTrue(opened.exists(), 'stopped old application must be relaunched')
        self.assertEqual(opened.read_text().splitlines(), ['old'])

    def test_mac_launch_failure_restores_old_app(self):
        result, target, staged, opened = self.run_mac_apply('launch')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual((target / 'version.txt').read_text(), 'old')
        self.assertEqual((staged / 'version.txt').read_text(), 'new')
        self.assertEqual(opened.read_text().splitlines(), ['new', 'old'])

    def test_mac_apply_success_control(self):
        result, target, staged, opened = self.run_mac_apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((target / 'version.txt').read_text(), 'new')
        self.assertFalse(staged.parent.exists())
        self.assertEqual(opened.read_text().splitlines(), ['new'])

    def test_native_packager_restores_old_output_on_verification_failure(self):
        output = self.root.resolve() / 'output/CampusKeep.app'
        output.mkdir(parents=True)
        (output / 'version.txt').write_text('old')
        source = self.root / 'public-source'
        icon = source / 'macos/Assets/CampusKeep.icns'
        icon.parent.mkdir(parents=True)
        icon.write_bytes(b'synthetic icon')

        def build_command(command, **kwargs):
            if command[0] == 'git':
                return SimpleNamespace(stdout='a' * 40)
            if command[0] == 'xcrun':
                Path(command[command.index('-o') + 1]).write_bytes(b'synthetic binary')
            if command[:4] == ['/usr/bin/codesign', '--verify', '--deep', '--strict'] and command[-1] == str(output):
                raise subprocess.CalledProcessError(1, command)
            return SimpleNamespace(returncode=0)

        with mock.patch.object(build_native.sys, 'platform', 'darwin'), \
                mock.patch.object(build_native, 'HERE', source), \
                mock.patch.object(build_native.subprocess, 'run', side_effect=build_command):
            with self.assertRaises(subprocess.CalledProcessError):
                build_native.build(output, allow_unmanifested_test_bundle=True)
        self.assertEqual((output / 'version.txt').read_text(), 'old')
        self.assertEqual(sorted(p.name for p in output.iterdir()), ['version.txt'])


if __name__ == '__main__':
    unittest.main()
