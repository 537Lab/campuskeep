"""新用户端到端全链路测试：首次配置 Canvas、可选同步与上传策略、本地云盘目录镜像（含真实 rc_runtime 写隔离校验）及老配置无缝继承。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class NewUserE2EFlowTest(unittest.TestCase):
    def test_fresh_user_canvas_setup_sync_policy_and_cloud_folder_under_rc_sandbox(self):
        # 在独立子进程里真实激活 rc_runtime.activate() 审计钩子，验证零绕过、全链路真实可用
        script = r"""
import datetime as dt, hashlib, json, os, pathlib, sys, tempfile, time
sys.path.insert(0, %r)

base = pathlib.Path(tempfile.mkdtemp(prefix='ck-e2e-')).resolve()
private = base / 'Stable'
data = private / 'data'
rec = private / 'recordings'
logs = private / 'logs'
for d in (private, data, rec, logs):
    d.mkdir(parents=True, mode=0o700, exist_ok=True)
cfg_path = private / 'config.json'
cfg_path.write_text(json.dumps({
    'canvas_url': 'https://canvas.example.invalid',
    'data_root': str(data),
    'recordings_root': str(rec),
    'rc_offline': True,
    'rc2_desktop': False,
    'hide_synthetic_courses': True,
    'rc4': True, 'rc41': True, 'rc5': True, 'rc52': True, 'rc53': True, 'rc531': True,
}), encoding='utf-8')
cfg_path.chmod(0o600)

os.environ['CAMPUSKEEP_CONFIG'] = str(cfg_path)
sys.argv = ['workbench_server.py', '--root', str(data), '--no-background', '--offline-rc']

import rc_runtime
# 真实激活审计沙箱（含 guarded_open 与 sys.addaudithook）
rc_runtime.activate()

# 1. 验证普通向外部目录写入依然被沙箱严密拦截
outside_forbidden = base / 'should_be_blocked.txt'
try:
    outside_forbidden.write_text('blocked', encoding='utf-8')
    raise AssertionError('expected rc_write_isolation outside cloud sync')
except PermissionError as err:
    assert 'rc_write_isolation' in str(err), err

# 2. 构造课程与本地已下载课件，初始化 Workbench + rc_runtime.configure
from sync import Store
from local_files import version
from study_portal import build as build_portal
import workbench_server

clock = dt.datetime.now(dt.timezone.utc).isoformat()
store = Store(data)
store.ingest('account', 'known_courses', [
    {'id': 101, 'course_code': 'CS101', 'name': 'CS101 Intro', 'workflow_state': 'available',
     'enrollments': [{'type': 'student', 'enrollment_state': 'active'}]}
], 'e2e-courses', observed_at=clock)
raw = b'%%PDF-1.4\nhello campuskeep\n'
fbody = {'id': 501, 'course_id': 101, 'folder_id': 11, 'filename': 'Week1_Slides.pdf',
         'display_name': 'Week1_Slides.pdf', 'content-type': 'application/pdf',
         'size': len(raw), 'updated_at': clock, 'url': 'https://canvas.example.edu/files/501/download'}
rev = version(fbody)
fp = data / 'courses' / 'course_101' / 'files' / '501' / rev / 'Week1_Slides.pdf'
fp.parent.mkdir(parents=True, exist_ok=True)
fp.write_bytes(raw)
store.db.execute('insert into downloads values(?,?,?,?,?)', ('course_101', '501', rev, str(fp), hashlib.sha256(raw).hexdigest()))
store.db.commit()
store.ingest('course_101', 'files', [fbody], 'e2e-files', observed_at=clock)
store.db.close()
build_portal(data)

wb = workbench_server.Workbench(data, rec, '/nonexistent')
rc_runtime.configure(wb)

# 3. 测试 setup_canvas 同时兼容 confirm=True 与 consent=True（模拟 channel）
import channel_credentials
channel_credentials.configured_channel = lambda: 'stable'
wb.desktop_sync.config['app_channel'] = 'stable'
res_setup = wb.action({'action': 'setup_canvas', 'origin': 'https://canvas.example.edu', 'confirm': True})
assert res_setup['ok'] is True and res_setup['origin'] == 'https://canvas.example.edu'
# 同一域名再次用 consent=True 亦兼容不报错
res_setup2 = wb.action({'action': 'setup_canvas', 'origin': 'https://canvas.example.edu', 'consent': True})
assert res_setup2['ok'] is True

# 4. 测试真实选课 + 同步策略：所有合法间隔（30/60/120/240）及模式（periodic/launch/manual）均可自由切换
wb.desktop_sync.save(dict(wb.desktop_sync.state(), discovered_courses=[{'id': 101, 'course_code': 'CS101', 'name': 'CS101 Intro'}]))
sel = wb.action({'action': 'select_courses', 'courses': [101]})
assert sel['ok'] is True
for mode, interval in (('periodic', 120), ('periodic', 60), ('periodic', 30), ('periodic', 240), ('launch', 120), ('manual', 120)):
    r = wb.action({
        'action': 'configure_auto_sync',
        'mode': mode,
        'courses': [101] if mode != 'manual' else [],
        'interval': interval,
        'consent': mode != 'manual',
        'recovery_consent': mode != 'manual',
    })
    assert r['ok'] is True
    cur = wb.overview()['auto_sync']
    assert cur['mode'] == mode and cur['interval'] == interval

# 5. 测试本地云盘文件夹模式（末级目录尚不存在，自动创建并完整镜像，且不被 rc_write_isolation 拦截）
drive_parent = base / 'MockGoogleDrive'
drive_parent.mkdir(mode=0o700)
drive_target = drive_parent / 'CampusKeepMirror'
saved = wb.action({'action': 'cloud_sync_settings', 'type': 'folder', 'folder': str(drive_target), 'auto_upload': True})
assert saved['ok'] is True
assert saved['cloud_sync']['config']['type'] == 'folder'
assert saved['cloud_sync']['config']['auto_upload'] is True

# 拒绝危险路径（如用户家目录或根目录）
for bad in ('/', str(pathlib.Path.home())):
    try:
        wb.action({'action': 'cloud_sync_settings', 'type': 'folder', 'folder': bad})
        raise AssertionError('should reject unsafe folder: ' + bad)
    except ValueError:
        pass

wb.action({'action': 'cloud_sync_run', 'consent': True})
for _ in range(50):
    cs = wb.overview()['cloud_sync']
    if cs['status'] in ('success', 'failed'):
        break
    time.sleep(0.1)
assert cs['status'] == 'success', cs
mirrored = list(drive_target.rglob('Week1_Slides.pdf'))
assert len(mirrored) == 2 and all(p.read_bytes() == raw for p in mirrored), mirrored
assert any('我的课程' in p.parts for p in mirrored), mirrored
assert len(list(drive_target.rglob('BRIDGE_STATUS.txt'))) == 1

# 6. 云盘同步结束后，沙箱写隔离立即恢复，外部非法写依然被拦住
try:
    (drive_parent / 'escape.txt').write_text('no', encoding='utf-8')
    raise AssertionError('expected rc_write_isolation restored after cloud sync')
except PermissionError as err:
    assert 'rc_write_isolation' in str(err), err

# 6b. 测试自定义 rclone_bin 路径在真实 rc_runtime 沙箱下完整执行 lsf -> copy -> check -> copyto 并写入进度与结果
fake_rclone = private / 'tmp' / 'custom-rclone-wrapper'
rclone_log = private / 'tmp' / 'rclone_calls.log'
fake_rclone.write_text(
    '#!/bin/sh\n'
    'echo "$@" >> "' + str(rclone_log) + '"\n'
    'if [ "$1" = "copy" ] || [ "$1" = "check" ]; then\n'
    '  echo \'{"stats":{"bytes":128,"transfers":1,"checks":1,"errors":0}}\' >&2\n'
    'fi\n'
    'exit 0\n',
    encoding='utf-8',
)
fake_rclone.chmod(0o700)
saved_rc = wb.action({
    'action': 'cloud_sync_settings',
    'type': 'rclone',
    'remote': 'mock:CampusKeep-Lib',
    'rclone_bin': str(fake_rclone),
    'auto_upload': True,
})
assert saved_rc['ok'] is True
wb.action({'action': 'cloud_sync_run', 'consent': True})
for _ in range(80):
    cs = wb.overview()['cloud_sync']
    if cs['status'] in ('success', 'failed'):
        break
    time.sleep(0.1)
assert cs['status'] == 'success', cs
calls = rclone_log.read_text(encoding='utf-8').splitlines()
assert any(c.startswith('lsf ') for c in calls), calls
assert any(c.startswith('copy ') for c in calls), calls
assert any(c.startswith('check ') for c in calls), calls
assert any(c.startswith('copyto ') for c in calls), calls
assert (data / 'CLOUD_PROGRESS.json').is_file()
assert json.loads((data / 'CLOUD_RESULT.json').read_text(encoding='utf-8'))['status'] == 'remote_check_passed'

# 7. 验证老配置升级继承：移除 auto_upload 后仍默认继承 True，保留已有 remote/folder
wb.store.set_setting('cloud_sync_config', {'type': 'rclone', 'remote': 'gdrive:Study'})
snap = wb.overview()['cloud_sync']
assert snap['config']['type'] == 'rclone'
assert snap['config']['remote'] == 'gdrive:Study'
assert snap['config']['auto_upload'] is True

# 8. 验证 detect_cloud_folders 纯只读云盘探测动作正常返回安全路径结构（且绝不推荐无法接 AI 的 iCloud Drive）
detected = wb.action({'action': 'detect_cloud_folders'})
assert detected['ok'] is True and isinstance(detected.get('folders'), list), detected
for item in detected['folders']:
    assert item.get('provider') in ('google_drive', 'onedrive', 'dropbox')
    assert item.get('folder', '').endswith('CampusKeep')

# 9. 验证一键登录 Google 账号直传（cloud_quick_connect_start）与一键关闭云盘同步全流程
managed_bin_dir = private / 'bin'
managed_bin_dir.mkdir(mode=0o700, exist_ok=True)
managed_rclone = managed_bin_dir / 'rclone'
qc_log = private / 'tmp' / 'qc_calls.log'
managed_rclone.write_text(
    '#!/bin/sh\n'
    'echo "$@" >> "' + str(qc_log) + '"\n'
    'if [ "$3" = "config" ] && [ "$4" = "create" ]; then\n'
    '  echo "NOTICE: Please go to the following link: http://127.0.0.1:53682/auth?state=test123"\n'
    '  printf "[campuskeep_gdrive]\\ntype = drive\\n" > "$2"\n'
    'fi\n'
    'exit 0\n',
    encoding='utf-8',
)
managed_rclone.chmod(0o700)
qc_res = wb.action({'action': 'cloud_quick_connect_start', 'provider': 'google_drive', 'consent': True})
assert qc_res['ok'] is True
for _ in range(80):
    qc = wb.overview()['cloud_sync']['quick_connect']
    if qc['status'] in ('success', 'failed'):
        break
    time.sleep(0.1)
assert qc['status'] == 'success', qc
cur_cloud = wb.overview()['cloud_sync']
assert cur_cloud['config']['type'] == 'rclone'
assert cur_cloud['config']['remote'] == 'campuskeep_gdrive:CampusKeep'
assert cur_cloud['config']['auto_upload'] is True
assert (private / 'rclone.conf').is_file()
qc_calls = qc_log.read_text(encoding='utf-8').splitlines()
assert any('config create campuskeep_gdrive drive' in c for c in qc_calls), qc_calls
assert any('mkdir campuskeep_gdrive:CampusKeep' in c for c in qc_calls), qc_calls

# 10. 验证一键关闭云盘同步
dis = wb.action({'action': 'cloud_sync_settings', 'type': 'disabled', 'auto_upload': False})
assert dis['ok'] is True
assert dis['cloud_sync']['config']['type'] == 'disabled'

# 11. 验证新用户欢迎引导完成状态持久化与类型校验，以及自定义十六进制课程主题色无 NameError
w_ok = wb.action({'action': 'workspace_preferences', 'setup_wizard_completed': True})
assert w_ok['ok'] is True
assert wb.overview()['workspace_preferences']['setup_wizard_completed'] is True
tone_ok = wb.action({'action': 'workspace_preferences', 'course_tones': {'course_101': '#3b82f6'}})
assert tone_ok['ok'] is True
assert wb.overview()['workspace_preferences']['course_tones']['course_101'] == '#3b82f6'
try:
    wb.action({'action': 'workspace_preferences', 'setup_wizard_completed': 'yes'})
    raise AssertionError('should reject non-bool setup_wizard_completed')
except ValueError:
    pass

print('NEW_USER_E2E_ALL_PASS')
""" % (str(REPO / "src"),)
        if sys.platform == "win32":
            # Windows 不启用 POSIX rc_runtime.activate()；仅测试跨平台配置兼容性与路径解析
            self.skipTest("POSIX rc_runtime sandbox test runs on macOS/Linux")
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("NEW_USER_E2E_ALL_PASS", proc.stdout)

    def test_welcome_setup_wizard_markup_and_settings_reopen_entry(self):
        html = (REPO / "src/web/index.html").read_text(encoding="utf-8")
        js = (REPO / "src/web/app.js").read_text(encoding="utf-8")
        css = (REPO / "src/web/app.css").read_text(encoding="utf-8")
        self.assertIn('id="welcome-wizard"', html)
        self.assertIn("shouldAutoOpenWelcomeWizard", js)
        self.assertIn("setup_wizard_completed", js)
        self.assertIn('id="reopen-welcome-guide-btn"', js)
        self.assertIn('data-open-welcome-wizard="0"', js)
        self.assertIn(".ck-welcome-modal", css)
        # 严格零内联样式 CSP：向导模板中不允许出现 style=
        wiz_start = js.index("function renderWelcomeWizard()")
        wiz_end = js.index("function showModalHtml(", wiz_start)
        self.assertNotIn("style=", js[wiz_start:wiz_end])


if __name__ == "__main__":
    unittest.main()
