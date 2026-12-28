"""Tests for UX polish, zero-pollution demo semester, and printable A4 HTML export."""
from collections import OrderedDict
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

import cheatsheet_export
import demo_semester
import workbench_server


def _sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _http_req(url: str, *, method='GET', data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


class DemoModeIsolationAndDataTests(unittest.TestCase):
    def test_synthetic_demo_semester_content_and_no_university_binding(self):
        fixed_now = 1_800_000_000.0
        view, ledger = demo_semester.build_synthetic_demo_cheatsheet_source(now=fixed_now)
        serialized = (json.dumps(view, ensure_ascii=False) + json.dumps(ledger, ensure_ascii=False)).lower()
        for forbidden in ('cityu', 'cityuhk', 'hk.cityu', 'city university of hong kong'):
            self.assertNotIn(forbidden, serialized)

        codes = {c['course_code'] for c in view['courses']}
        self.assertEqual(codes, {'CS101', 'STAT202', 'ECON105', 'WRIT102'})

        tp = view['tonight_priority']
        self.assertTrue(tp['offline_ready'])
        self.assertEqual(tp['canvas_requests'], 0)
        self.assertGreaterEqual(len(tp['top_items']), 2)
        self.assertTrue(any(item['tier'] == 1 for item in tp['top_items']), '应包含 48h 紧急任务')
        self.assertTrue(len(tp['needs_attention']) >= 1, '应包含无截止/待确认事项')

        # Exam authority includes both conflict (STAT202) and clean non-conflict (CS101)
        by_code = {c['course_code']: c for c in view['courses']}
        self.assertTrue(any(r.get('conflict') for r in by_code['STAT202']['exam_authority']))
        self.assertFalse(any(r.get('conflict') for r in by_code['CS101']['exam_authority']))

        # Submission guard has main + backup entry
        lab4 = next(t for t in view['tasks'] if 'Lab 4' in t['title'])
        roles = {g['role'] for g in lab4['submission_guard']}
        self.assertEqual(roles, {'main', 'backup'})

        # Material ledger covers all 3 alert types
        self.assertGreaterEqual(ledger['summary']['silently_replaced'], 1)
        self.assertGreaterEqual(ledger['summary']['local_hash_drift'], 1)
        self.assertGreaterEqual(ledger['summary']['missing_local_copy'], 1)

        # Every demo task is clearly marked synthetic/unverified
        for task in view['tasks']:
            self.assertTrue(task['demo'])
            self.assertFalse(task['source_verified'])
            self.assertFalse(task['deadline_authoritative'])
            self.assertTrue(task['canvas_status']['demo'])
            self.assertFalse(task['canvas_status']['current'])

    def test_runtime_demo_mode_http_isolation_does_not_mutate_real_files(self):
        with tempfile.TemporaryDirectory(prefix='campuskeep-demo-http-') as tmp:
            base = Path(tmp)
            data_root = base / 'data'
            data_root.mkdir()
            config_file = base / 'config.json'
            config_data = {
                'canvas_url': 'https://canvas.example.edu',
                'data_root': str(data_root),
            }
            config_file.write_text(json.dumps(config_data), encoding='utf-8')
            recordings = base / 'recordings'
            recordings.mkdir()

            with patch.dict(os.environ, {'CAMPUSKEEP_CONFIG': str(config_file)}), \
                 patch.object(workbench_server, 'OFFLINE_RC', False):
                wb = workbench_server.Workbench(data_root, recordings, 'missing-helper')
                wb.recordings_snapshot = lambda: {'rows': [], 'error': None, 'state': 'disabled'}
                # Seed one real personal task in SQLite
                real_key = wb.store.add_task({'title': 'REAL_PRIVATE_TASK', 'course': 'REAL101'})
                db_path = data_root / 'workbench.sqlite3'
                cfg_hash_before = _sha256_bytes(config_file)
                db_hash_before = _sha256_bytes(db_path)

                port = _pick_free_port()
                server = ThreadingHTTPServer(('127.0.0.1', port), workbench_server.Handler)
                server.wb = wb
                server.no_background = True
                server._state_epoch = 0
                server._state_response_cache = OrderedDict()
                server._state_response_lock = threading.Lock()
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                origin = f'http://127.0.0.1:{port}'
                post_headers = {
                    'Content-Type': 'application/json',
                    'Origin': origin,
                    'X-Canvas-Study-Token': wb.token,
                }
                try:
                    # Invalid payload rejected
                    code, _, raw = _http_req(
                        f'{origin}/api/demo-mode',
                        method='POST',
                        data=json.dumps({'enabled': 'yes'}).encode('utf-8'),
                        headers=post_headers,
                    )
                    self.assertEqual(code, 400)
                    self.assertEqual(json.loads(raw)['error'], 'demo_mode_invalid')

                    # Enable in-memory demo mode
                    code, _, raw = _http_req(
                        f'{origin}/api/demo-mode',
                        method='POST',
                        data=json.dumps({'enabled': True}).encode('utf-8'),
                        headers=post_headers,
                    )
                    self.assertEqual(code, 200)
                    body = json.loads(raw)
                    self.assertTrue(body['ok'])
                    self.assertTrue(body['demo_mode'])
                    self.assertFalse(body['persistent'])

                    # /api/state returns synthetic demo view, NOT real private task
                    code, _, raw = _http_req(f'{origin}/api/state')
                    self.assertEqual(code, 200)
                    state = json.loads(raw)
                    self.assertIn('demo_semester', state)
                    self.assertIn('示例学期', state['demo_semester']['label'])
                    self.assertNotIn('REAL_PRIVATE_TASK', json.dumps(state, ensure_ascii=False))

                    # Writes are strictly rejected in demo mode
                    code, _, raw = _http_req(
                        f'{origin}/api/action',
                        method='POST',
                        data=json.dumps({'action': 'add_task', 'title': 'SHOULD_FAIL', 'course': 'CS101'}).encode('utf-8'),
                        headers=post_headers,
                    )
                    self.assertEqual(code, 400)
                    self.assertEqual(json.loads(raw)['error'], 'demo_mode_read_only')

                    # Demo material-ledger and cheatsheet HTML/MD work without real history.sqlite3
                    code, headers, raw = _http_req(f'{origin}/api/course-cheatsheet.html?course=course_9102')
                    self.assertEqual(code, 200)
                    self.assertIn('text/html', headers.get('Content-Type', ''))
                    html_doc = raw.decode('utf-8')
                    self.assertIn('callout-route', html_doc)
                    self.assertIn('callout-trap', html_doc)
                    self.assertNotIn(':::', html_doc)
                    self.assertIn('STAT202', html_doc)

                    code, _, raw = _http_req(f'{origin}/api/material-ledger?course=course_9101')
                    self.assertEqual(code, 200)
                    ledger_json = json.loads(raw)
                    self.assertEqual(ledger_json['summary']['silently_replaced'], 1)

                    # Exit demo mode -> real task returns intact
                    code, _, raw = _http_req(
                        f'{origin}/api/demo-mode',
                        method='POST',
                        data=json.dumps({'enabled': False}).encode('utf-8'),
                        headers=post_headers,
                    )
                    self.assertEqual(code, 200)
                    self.assertFalse(json.loads(raw)['demo_mode'])

                    code, _, raw = _http_req(f'{origin}/api/state')
                    self.assertEqual(code, 200)
                    restored = json.loads(raw)
                    self.assertNotIn('demo_semester', restored)
                    self.assertTrue(any(t['key'] == real_key for t in restored['tasks']))

                    # Real config.json and SQLite bytes are strictly untouched
                    self.assertEqual(_sha256_bytes(config_file), cfg_hash_before)
                    self.assertEqual(_sha256_bytes(db_path), db_hash_before)
                    self.assertFalse((data_root / 'history.sqlite3').exists())
                finally:
                    server.shutdown()
                    server.server_close()


class PrintableCheatsheetHtmlTests(unittest.TestCase):
    def test_cheatsheet_html_xss_escape_fences_and_zero_external_links(self):
        overview = {
            'courses': [{
                'scope': 'course_77',
                'course_code': 'CS77<script>alert(1)</script>',
                'course_name': '算法导论',
                'exam_authority': [{
                    'exam': '期末',
                    'field': 'a4',
                    'conflict': True,
                    'versions': [
                        {
                            'value': '<img src=x onerror=alert(2)> 单面 A4',
                            'source_title': '大纲 <b>v1</b>',
                            'source_at': '2026-10-01T00:00:00Z',
                            'observed_at': '2026-10-02T00:00:00Z',
                        },
                        {
                            'value': '双面 A4 :::trap 注入',
                            'source_title': '公告"引号"',
                            'source_at': '2026-10-10T00:00:00Z',
                            'observed_at': '2026-10-11T00:00:00Z',
                        },
                    ],
                }],
            }],
            'tasks': [{
                'key': 'course_77/assignments/1',
                'scope': 'course_77',
                'title': 'HW1 <svg onload=alert(3)>',
                'priority': 'high',
                'due_at': '2026-12-01T10:00:00Z',
                'submission_guard': [{
                    'key': 'course_77/assignments/1',
                    'role': 'backup',
                    'title': 'Backup 入口',
                    'allowed_extensions': ['pdf'],
                    'naming': ['HW1_<id>.pdf'],
                }],
            }],
            'announcements': [{
                'key': 'course_77/announcements/1',
                'scope': 'course_77',
                'title': '通知 <script>evil()</script>',
                'published_at': '2026-10-12T08:00:00Z',
                'summary': '请核对考场 :::route fake',
            }],
        }
        ledger = {'status': 'ok', 'note': '仅本地记录', 'courses': {'course_77': {}}}
        self.assertIsNone(cheatsheet_export.export_course_cheatsheet_html(overview, ledger, 'course_999'))

        doc = cheatsheet_export.export_course_cheatsheet_html(overview, ledger, 'course_77', nonce='abc123nonce')
        self.assertIsNotNone(doc)
        # XSS payloads are strictly escaped
        for raw_xss in ('<script>alert(1)</script>', '<img src=x onerror=alert(2)>',
                        '<svg onload=alert(3)>', '<script>evil()</script>'):
            self.assertNotIn(raw_xss, doc)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', doc)
        self.assertIn('&lt;img src=x onerror=alert(2)&gt;', doc)
        self.assertIn('&lt;svg onload=alert(3)&gt;', doc)

        # Fences rendered cleanly as blue route / red trap cards with zero raw :::
        self.assertIn('class="callout callout-route"', doc)
        self.assertIn('class="callout callout-trap"', doc)
        self.assertNotIn(':::', doc)

        # A4 two-column print styles & screen-only print button
        self.assertIn('@page { size: A4; margin: 10mm; }', doc)
        self.assertIn('column-count: 2;', doc)
        self.assertIn('@media print', doc)
        self.assertIn('打印 / 存为 A4 PDF', doc)
        self.assertIn('nonce="abc123nonce"', doc)
        self.assertNotIn('onclick=', doc.lower())

        # Zero external links/assets
        self.assertNotIn('http://', doc)
        self.assertNotIn('https://', doc)

    def test_cheatsheet_html_http_route_csp_headers(self):
        with tempfile.TemporaryDirectory(prefix='campuskeep-sheet-http-') as tmp:
            base = Path(tmp)
            data_root = base / 'data'
            data_root.mkdir()
            config_file = base / 'config.json'
            config_file.write_text(json.dumps({
                'canvas_url': 'https://canvas.example.edu',
                'data_root': str(data_root),
            }), encoding='utf-8')
            with patch.dict(os.environ, {'CAMPUSKEEP_CONFIG': str(config_file)}), \
                 patch.object(workbench_server, 'OFFLINE_RC', True):
                wb = workbench_server.Workbench(data_root, base / 'recordings', 'missing-helper')
                demo_semester.set_runtime_demo_mode(wb, True)
                port = _pick_free_port()
                server = ThreadingHTTPServer(('127.0.0.1', port), workbench_server.Handler)
                server.wb = wb
                server.no_background = True
                server._state_epoch = 0
                server._state_response_cache = OrderedDict()
                server._state_response_lock = threading.Lock()
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    code, headers, raw = _http_req(f'http://127.0.0.1:{port}/api/course-cheatsheet.html?course=course_9101')
                    self.assertEqual(code, 200)
                    self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
                    self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
                    csp = headers.get('Content-Security-Policy', '')
                    self.assertRegex(csp, r"script-src 'nonce-[A-Za-z0-9_-]+'")
                    m = re.search(r"nonce-([A-Za-z0-9_-]+)", csp)
                    self.assertIn(f'nonce="{m.group(1)}"', raw.decode('utf-8'))

                    # Also confirm markdown route still works under OFFLINE_RC
                    code_md, headers_md, raw_md = _http_req(f'http://127.0.0.1:{port}/api/course-cheatsheet.md?course=course_9101')
                    self.assertEqual(code_md, 200)
                    self.assertIn('text/markdown', headers_md.get('Content-Type', ''))
                    self.assertIn(':::route', raw_md.decode('utf-8'))
                finally:
                    server.shutdown()
                    server.server_close()


class FrontendAndPublicDocsTests(unittest.TestCase):
    def test_frontend_zero_inline_scripts_and_plain_chinese_copy(self):
        index_html = (ROOT / 'src/web/index.html').read_text(encoding='utf-8')
        # Zero inline scripts or inline event handlers
        for script_tag in re.findall(r'<script\b[^>]*>.*?</script>', index_html, flags=re.S | re.I):
            self.assertRegex(script_tag, r'src="/[^"]+"')
        self.assertNotRegex(index_html, r'\bon[a-z]+\s*=')

        app_js = (ROOT / 'src/web/app.js').read_text(encoding='utf-8')
        required = (
            '先看示例学期（免登录）',
            '连接我的 Canvas',
            '当前为示例学期（合成演示数据，不会写入你的真实文件）',
            '退出示例 / 连接我的 Canvas',
            '本机离线整理 · 不上传数据',
            '老师改了哪些课件',
            '本次未重新联网，以上次同步记录为准',
            '已开放',
            '需要留意（已过截止或未标明截止时间）',
            'New Access Token',
            '生成一串只给本软件读取用的钥匙',
            '系统钥匙串',
            '一键撤销',
            '若学校禁用了个人 Token',
            '考前须知单',
            '导出 .md 底稿',
            '/api/course-cheatsheet.html?course=',
            '/api/demo-mode',
        )
        for text in required:
            self.assertIn(text, app_js, f'缺少必需文案: {text}')

        obsolete = (
            '纯本地分层 · 零联网',
            '课件变动与本地差异账本',
            'Available（开放）',
            '待确认（已过期未交 / 无截止日期）',
            '稍后配置，先逛逛',
            '本轮未重新核实',
        )
        for text in obsolete:
            self.assertNotIn(text, app_js, f'仍残留旧工程味文案: {text}')

        # Verify syntax with node when available
        node = shutil.which('node')
        if node:
            res = subprocess.run([node, '--check', str(ROOT / 'src/web/app.js')], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)

            # Verify renderExamAuthority collapses when clear and auto-expands on conflict or missing
            m = re.search(r'(  const EXAM_FIELDS = \{.*?\n  function renderExamAuthority\(course, expanded\) \{.*?\n  \})\n\n  function renderSubmissionGuard', app_js, flags=re.S)
            self.assertIsNotNone(m)
            js_check = f'''
const E = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
const courseCode = (c) => c.course_code || c.code || '';
const fmtFullDate = (v) => String(v || '');
const fmtDate = (v) => String(v || '');
const ts = (v) => (v ? Date.parse(v) / 1000 : null);
{m.group(1)}
const clearCourse = {{
  course_code: 'CS101',
  exam_authority: [
    {{ exam: '期中', field: 'mode', conflict: false, versions: [{{ value: '闭卷', source_title: '大纲', observed_at: '2026-10-01' }}] }},
    {{ exam: '期中', field: 'a4', conflict: false, versions: [{{ value: '可带一张 A4', source_title: '公告', observed_at: '2026-10-02' }}] }},
    {{ exam: '期中', field: 'calculator', conflict: false, versions: [{{ value: '可用计算器', source_title: '公告', observed_at: '2026-10-02' }}] }},
  ],
}};
const clearHtml = renderExamAuthority(clearCourse, true);
if (/\\bopen>/.test(clearHtml)) throw new Error('清晰无冲突考规必须默认收起');
if (!clearHtml.includes('闭卷 · 可带一张 A4 · 可用计算器')) throw new Error('缺少紧凑摘要文案: ' + clearHtml);

const conflictCourse = {{
  course_code: 'STAT202',
  exam_authority: [
    {{ exam: '期末', field: 'a4', conflict: true, versions: [
      {{ value: '单面 A4', source_title: '大纲 v1', observed_at: '2026-10-01' }},
      {{ value: '双面 A4', source_title: '新公告', observed_at: '2026-10-03' }},
    ] }},
  ],
}};
const conflictHtml = renderExamAuthority(conflictCourse, false);
if (!/\\bopen>/.test(conflictHtml)) throw new Error('冲突考规必须自动展开');
if (!conflictHtml.includes('《大纲 v1》') || !conflictHtml.includes('《新公告》')) throw new Error('必须标明原文来源');

const missingCourse = {{
  course_code: 'ECON105',
  exam_authority: [
    {{ exam: '期中', field: 'mode', conflict: false, versions: [{{ value: '未提供', source_title: '大纲', observed_at: '2026-10-01' }}] }},
  ],
}};
const missingHtml = renderExamAuthority(missingCourse, false);
if (!/\\bopen>/.test(missingHtml)) throw new Error('关键项缺失考规必须自动展开');
console.log('OK');
'''
            check_res = subprocess.run([node, '-e', js_check], capture_output=True, text=True, timeout=10)
            self.assertEqual(check_res.returncode, 0, check_res.stderr + check_res.stdout)

    def test_public_docs_and_active_rc2_have_no_specific_university_binding(self):
        files = [
            ROOT / 'PUBLIC_RELEASE_CHECKLIST.md',
            ROOT / 'docs/features-and-dependencies.md',
            ROOT / 'docs/privacy.md',
            ROOT / 'docs/setup.md',
            ROOT / 'docs/windows-roadmap.md',
        ]
        for path in files:
            content = path.read_text(encoding='utf-8').lower()
            self.assertNotIn('cityuhk', content, str(path))
            self.assertNotIn('cityu', content, str(path))

        rc2 = (ROOT / 'src/rc2_multicourse.py').read_text(encoding='utf-8')
        self.assertNotIn('CityU-Study', rc2)
        self.assertNotIn('https://canvas.cityu.edu.hk', rc2)

        # Confirm 36 built-in school presets remain intact
        app_js = (ROOT / 'src/web/app.js').read_text(encoding='utf-8')
        block = re.search(r'const CANVAS_SCHOOL_PRESETS = \[(.*?)\];', app_js, flags=re.S)
        self.assertIsNotNone(block)
        entries = re.findall(r"origin:\s*'https://", block.group(1))
        self.assertEqual(len(entries), 36)

    def test_demo_tasks_local_files_shape_and_attachments_for_array_guard(self):
        view, _ledger = demo_semester.build_synthetic_demo_cheatsheet_source(now=1_800_000_000.0)
        for task in view['tasks']:
            self.assertIsInstance(task.get('local_files'), dict)
            self.assertIsInstance(task['local_files'].get('entries'), list)

        node = shutil.which('node')
        if node:
            app_js = (ROOT / 'src/web/app.js').read_text(encoding='utf-8')
            m = re.search(r'function attachmentsFor\(item\)\s*\{.*?\n\s*\}', app_js, flags=re.S)
            self.assertIsNotNone(m)
            js_check = (
                'const fileBlock = { BLOCKED: true };\n'
                + m.group(0)
                + '\nconst a = attachmentsFor({ local_files: [] });'
                + '\nif (!Array.isArray(a) || a.length !== 0) throw new Error("array local_files must not crash");'
                + '\nconst b = attachmentsFor({ local_files: { entries: [{ key: "k1", status: "AVAILABLE" }] } });'
                + '\nif (b.length !== 1) throw new Error("valid entries expected");'
                + '\nconsole.log("OK");'
            )
            res = subprocess.run([node, '-e', js_check], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)


if __name__ == '__main__':
    unittest.main()
