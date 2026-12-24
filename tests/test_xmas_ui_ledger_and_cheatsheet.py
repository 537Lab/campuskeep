"""Unit & VM tests for A4 cheat sheet export and on-demand material ledger UI."""
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cheatsheet_export import export_course_cheatsheet_markdown
from sync import BIND_DOWNLOAD, Store, digest, packed
import workbench_server


def _check_balanced_fences(markdown):
    """Verify `:::route` / `:::trap` blocks open and close cleanly."""
    stack = []
    for lineno, line in enumerate(markdown.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith(':::route') or stripped.startswith(':::trap'):
            if stack:
                raise AssertionError(f'Nested fence at line {lineno}: {stripped}')
            stack.append(stripped)
        elif stripped == ':::':
            if not stack:
                raise AssertionError(f'Unmatched closing fence at line {lineno}')
            stack.pop()
    if stack:
        raise AssertionError(f'Unclosed fences: {stack}')


class CheatsheetExportTests(unittest.TestCase):
    def test_missing_course_returns_none(self):
        self.assertIsNone(export_course_cheatsheet_markdown({'courses': []}, {}, 'course_101'))
        self.assertIsNone(export_course_cheatsheet_markdown({'courses': [{'scope': 'course_202'}]}, None, 'course_101'))
        self.assertIsNone(export_course_cheatsheet_markdown(None, {}, 'course_101'))
        self.assertIsNone(export_course_cheatsheet_markdown({'courses': [{'scope': 'course_101'}]}, {}, ''))

    def test_full_markdown_with_authority_guard_announcements_and_ledger(self):
        overview = {
            'courses': [{
                'scope': 'course_101',
                'course_code': 'CS101',
                'course_name': 'CS101 Intro to Algorithms',
                'exam_authority': [
                    {
                        'exam': '期末',
                        'field': 'mode',
                        'conflict': True,
                        'versions': [
                            {'value': '开卷', 'source_title': '公告 A', 'observed_at': '2026-12-01T00:00:00Z'},
                            {'value': '闭卷', 'source_title': '公告 B :::fake', 'observed_at': '2026-12-01T00:00:00Z'},
                        ],
                    },
                    {
                        'exam': '期末',
                        'field': 'a4',
                        'conflict': False,
                        'versions': [
                            {'value': '1 张单面 A4', 'source_title': '大纲', 'source_at': '2026-11-01T00:00:00Z'},
                            {'value': '最多 2 张双面 A4', 'source_title': '考前更新', 'source_at': '2026-12-10T00:00:00Z'},
                        ],
                    },
                    {
                        'exam': '期末',
                        'field': 'calculator',
                        'conflict': False,
                        'versions': [
                            {'value': '禁用可编程计算器', 'source_title': '考试须知', 'observed_at': '2026-12-05T00:00:00Z'},
                        ],
                    },
                    {
                        'exam': '期末',
                        'field': 'schedule',
                        'conflict': False,
                        'versions': [
                            {'value': '2026-12-20T09:00+08:00 – 2026-12-20T11:00+08:00',
                             'source_title': '日历', 'observed_at': '2026-12-05T00:00:00Z'},
                        ],
                    },
                    {
                        'exam': '',
                        'field': 'final_weight',
                        'conflict': False,
                        'versions': [
                            {'value': '60%', 'source_title': '评分细则', 'observed_at': '2026-11-02T00:00:00Z'},
                        ],
                    },
                ],
            }],
            'tasks': [
                {
                    'key': 'course_101/assignments/1',
                    'scope': 'course_101',
                    'title': 'HW 1 主提交入口',
                    'status': 'todo',
                    'priority': 'high',
                    'source_due_at': '2026-12-15T23:59:00Z',
                    'canvas_status': {'state': 'unsubmitted', 'label': '未提交'},
                    'submission_guard': [
                        {
                            'key': 'course_101/assignments/1',
                            'title': 'HW 1 主提交入口',
                            'role': 'main',
                            'allowed_extensions': ['pdf', 'zip'],
                            'naming': ['文件命名为 学号_HW1.pdf'],
                        },
                        {
                            'key': 'course_101/assignments/2',
                            'title': 'HW 1 Backup Portal',
                            'role': 'backup',
                            'allowed_extensions': ['pdf'],
                            'naming': [],
                        },
                    ],
                },
                {
                    'key': 'course_101/assignments/9',
                    'scope': 'course_101',
                    'title': 'Completed Lab',
                    'status': 'done',
                    'canvas_status': {'state': 'submitted', 'label': '已提交'},
                },
                {
                    'key': 'course_202/assignments/1',
                    'scope': 'course_202',
                    'title': 'Other Course Task',
                    'status': 'todo',
                },
            ],
            'announcements': [
                {
                    'key': f'course_101/announcements/{i}',
                    'scope': 'course_101',
                    'title': f'公告 {i:02d}',
                    'text': f'第 {i:02d} 条公告内容',
                    'published_at': f'2026-12-{i:02d}T10:00:00Z',
                }
                for i in range(1, 12)
            ] + [
                {
                    'key': 'course_202/announcements/1',
                    'scope': 'course_202',
                    'title': '他课公告',
                    'text': '不应混入',
                    'published_at': '2026-12-30T10:00:00Z',
                }
            ],
        }
        ledger = {
            'status': 'ok',
            'note': '依据本地同步历史，未向 Canvas 重新确认。',
            'courses': {
                'course_101': {
                    'silently_replaced': [{
                        'reason': 'same_name',
                        'old': {'id': '1', 'name': 'lec1.pdf', 'version': '11111111aa', 'hash8': 'deadbeef'},
                        'new': {'id': '2', 'name': 'lec1.pdf', 'version': '22222222bb', 'hash8': 'cafebabe'},
                    }],
                    'local_hash_drift': [{
                        'id': '3', 'name': 'notes.pdf', 'version': '33333333cc',
                        'hash8': 'aaaaaaaa', 'actual_hash8': 'bbbbbbbb',
                    }],
                    'missing_local_copy': [{
                        'id': '4', 'name': 'slides.pptx', 'version': '44444444dd',
                        'hash8': None, 'reason': 'not_downloaded',
                    }],
                },
            },
        }
        md = export_course_cheatsheet_markdown(overview, ledger, 'course_101')
        self.assertIsInstance(md, str)
        _check_balanced_fences(md)
        for token in (
            '# CS101 · Intro to Algorithms — A4 速查底稿',
            ':::route',
            ':::trap',
            '记录冲突',
            '最多 2 张双面 A4',
            '禁用可编程计算器',
            '60%',
            'HW 1 主提交入口',
            'HW 1 Backup Portal',
            '.pdf、.zip',
            '文件命名为 学号_HW1.pdf',
            '疑似静默替换（1 项）',
            'deadbeef',
            'cafebabe',
            '本地批注/文件差异（1 项）',
            'bbbbbbbb',
            '缺失本地副本（1 项）',
            'slides.pptx',
            '公告 11',
            '公告 04',
        ):
            self.assertIn(token, md)
        # Only top 8 newest announcements kept; Completed Lab & other course excluded.
        self.assertNotIn('公告 03', md)
        self.assertNotIn('Completed Lab', md)
        self.assertNotIn('Other Course Task', md)
        self.assertNotIn('他课公告', md)
        # Embedded ::: in source text cannot break studio fences.
        self.assertNotIn(':::fake', md)

    def test_clean_course_omits_ledger_alert_block(self):
        overview = {'courses': [{'scope': 'course_7', 'code': 'MATH100', 'name': 'Calculus'}],
                    'tasks': [], 'announcements': []}
        ledger = {'status': 'ok', 'courses': {'course_7': {
            'silently_replaced': [], 'local_hash_drift': [], 'missing_local_copy': [],
        }}}
        md = export_course_cheatsheet_markdown(overview, ledger, 'course_7')
        _check_balanced_fences(md)
        self.assertNotIn('课件变动与本地差异提醒', md)
        self.assertIn('MATH100 · Calculus', md)


class CheatsheetEndpointTests(unittest.TestCase):
    def _make_handler(self, path, wb):
        h = workbench_server.Handler.__new__(workbench_server.Handler)
        h.path = path
        h.headers = {'Host': '127.0.0.1:18591'}
        h.server = SimpleNamespace(wb=wb, no_background=True, _state_epoch=0, server_port=18591)
        h.wfile = io.BytesIO()
        state = {'status': None, 'headers': {}, 'json_replies': []}
        h.reply = lambda code, body, mime='application/json; charset=utf-8': state['json_replies'].append((code, body))
        h.send_response = lambda code: state.__setitem__('status', code)
        h.send_header = lambda k, v: state['headers'].__setitem__(k, v)
        h.end_headers = lambda: None
        return h, state

    def test_endpoint_headers_offline_rc_and_error_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            store = Store(root)
            try:
                old = dict(id=7, filename='第1讲.pdf', updated_at='2026-09-01T12:00:00Z')
                new = dict(id=7, filename='第1讲.pdf', updated_at='2026-09-02T12:00:00Z')
                store.ingest('course_101', 'files', [old], 'r1', observed_at='2026-09-01T13:00:00Z')
                store.ingest('course_101', 'files', [new], 'r2', observed_at='2026-09-02T13:00:00Z')
                ver = digest(packed({k: old.get(k) for k in ('id', 'updated_at', 'modified_at', 'size', 'filename')}).encode())
                path = root / 'courses' / 'course_101' / 'files' / '7' / ver / '第1讲.pdf'
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'modified')
                with store.db:
                    store.db.execute(BIND_DOWNLOAD, ('course_101', '7', ver, str(path), digest(b'original')))
            finally:
                store.db.close()

            overview = {
                'courses': [{'scope': 'course_101', 'course_code': 'CS 101"算法\r\n', 'course_name': '算法导论', 'exam_authority': []}],
                'tasks': [],
                'announcements': [],
            }
            wb = SimpleNamespace(root=root, token='tok-test', overview=lambda: overview)
            with patch.object(workbench_server, 'OFFLINE_RC', True):
                for bad in ('', '../etc', 'course_0', 'course_101/extra', 'group_12'):
                    q = f'/api/course-cheatsheet.md?course={bad}' if bad else '/api/course-cheatsheet.md'
                    h, st = self._make_handler(q, wb)
                    h.do_GET()
                    self.assertEqual(st['json_replies'], [(400, {'error': 'invalid_course_scope'})], bad)

                h404, st404 = self._make_handler('/api/course-cheatsheet.md?course=course_999', wb)
                h404.do_GET()
                self.assertEqual(st404['json_replies'], [(404, {'error': 'course_not_found'})])

                h200, st200 = self._make_handler('/api/course-cheatsheet.md?course=course_101', wb)
                h200.do_GET()
                self.assertEqual(st200['status'], 200)
                hdr = st200['headers']
                self.assertEqual(hdr['Content-Type'], 'text/markdown; charset=utf-8')
                disp = hdr['Content-Disposition']
                self.assertTrue(disp.isascii())
                self.assertNotIn('\r', disp)
                self.assertNotIn('\n', disp)
                self.assertRegex(disp, r'^attachment; filename="[A-Za-z0-9_-]+-cheatsheet\.md"$')
                self.assertEqual(hdr['Cache-Control'], 'no-store')
                self.assertEqual(hdr['X-Content-Type-Options'], 'nosniff')
                self.assertEqual(hdr['Referrer-Policy'], 'no-referrer')
                self.assertEqual(
                    hdr['Content-Security-Policy'],
                    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
                )
                body = h200.wfile.getvalue().decode('utf-8')
                self.assertIn('算法导论', body)
                self.assertIn('课件版本核对告警', body)
                self.assertIn('第1讲.pdf', body)
                _check_balanced_fences(body)


class FrontendLedgerAndCheatsheetUiTests(unittest.TestCase):
    def test_app_js_syntax(self):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'node is required')
        res = subprocess.run([node, '--check', str(ROOT / 'src/web/app.js')],
                             text=True, capture_output=True, timeout=15)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

    def test_course_page_export_link_and_on_demand_ledger_with_xss_escape(self):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'node is required')
        script = r"""
const assert = require('node:assert/strict');
const {Host, fixture, base} = require('./tests/starfleet_frontend_harness.cjs');

async function drain(host) {
  for (let i = 0; i < 80; i += 1) {
    await host.micro();
    if (host.tasks.length) { await host.step(); continue; }
    host.clock.runDue();
    await host.micro();
    if (!host.tasks.length) return;
  }
}

(async () => {
  const ledgerCalls = [];
  let mode = 'issues';
  const state = structuredClone(fixture);
  state.courses = [
    {scope: 'course_101', code: 'CS101', name: '算法导论'},
    {scope: 'course_202', code: 'MATH202', name: '线性代数'},
  ];
  state.local_files = {entries: []};
  state.app_update = {policy: 'manual'};

  const fetch = async (url) => {
    const parsed = new URL(url, base);
    if (parsed.pathname === '/api/ping') {
      return {ok: true, status: 200, json: async () => ({ok: true})};
    }
    if (parsed.pathname === '/api/state') {
      return {ok: true, status: 200, json: async () => structuredClone(state)};
    }
    if (parsed.pathname === '/api/material-ledger') {
      const sc = parsed.searchParams.get('course');
      ledgerCalls.push(sc);
      if (mode === 'error') {
        return {ok: false, status: 500, json: async () => ({error: '<err_xss>'})};
      }
      if (mode === 'clean') {
        return {ok: true, status: 200, json: async () => ({
          status: 'ok',
          note: '仅本地核对',
          courses: {[sc]: {silently_replaced: [], local_hash_drift: [], missing_local_copy: []}},
        })};
      }
      return {ok: true, status: 200, json: async () => ({
        status: 'ok',
        note: '依据本地 <script>alert(1)</script> 历史',
        courses: {
          [sc]: {
            silently_replaced: [{
              reason: 'same_name',
              old: {id: '1', name: '<img src=x onerror=alert(1)>.pdf', version: 'aaaa1111bbbb', hash8: '11111111'},
              new: {id: '2', name: 'new.pdf', version: 'cccc2222dddd', hash8: '22222222'},
            }],
            local_hash_drift: [{
              id: '3', name: 'note<b>.pdf', version: 'eeee3333ffff', hash8: '33333333', actual_hash8: '44444444',
            }],
            missing_local_copy: [{
              id: '4', name: 'missing"q.pptx', version: '555566667777', hash8: null, reason: 'path_missing',
            }],
          },
        },
      })};
    }
    throw new Error('Unexpected fetch: ' + url);
  };

  const host = new Host({state, fetch});
  await drain(host);
  assert.equal(ledgerCalls.length, 0, '启动时禁止自动请求 /api/material-ledger');

  host.location.hash = '#course?id=course_101&tab=files';
  await drain(host);
  assert.equal(ledgerCalls.length, 0, '进入课程资料页时也不得自动请求 /api/material-ledger');

  const actionsHtml = host.document.querySelector('#header-actions').innerHTML;
  assert.match(actionsHtml, /href="\/api\/course-cheatsheet\.html\?course=course_101"[^>]*>打印 A4 复习纸<\/a>/);
  assert.match(actionsHtml, /href="\/api\/course-cheatsheet\.md\?course=course_101"\s+download>导出 \.md 底稿<\/a>/);

  const content = host.document.querySelector('#content');
  assert.match(content.innerHTML, /老师改了哪些课件/);
  const btn = content.querySelector('[data-check-material-ledger="course_101"]');
  assert.ok(btn, '应渲染检查课件替换与本地差异按钮');

  btn.dispatchEvent({type: 'click', bubbles: true});
  await drain(host);
  assert.deepEqual(ledgerCalls, ['course_101']);
  const htmlIssues = host.document.querySelector('#content').innerHTML;
  assert.match(htmlIssues, /疑似静默替换/);
  assert.match(htmlIssues, /本地批注\/文件差异/);
  assert.match(htmlIssues, /缺失本地副本/);
  assert.doesNotMatch(htmlIssues, /<script>alert\(1\)<\/script>/);
  assert.doesNotMatch(htmlIssues, /<img src=x onerror=alert\(1\)>/);
  assert.match(htmlIssues, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  assert.match(htmlIssues, /&lt;img src=x onerror=alert\(1\)&gt;\.pdf/);

  // 切换至另一门课：缓存独立且不自动触发新请求
  host.location.hash = '#course?id=course_202&tab=files';
  await drain(host);
  assert.deepEqual(ledgerCalls, ['course_101']);
  mode = 'clean';
  host.document.querySelector('[data-check-material-ledger="course_202"]').dispatchEvent({type: 'click', bubbles: true});
  await drain(host);
  assert.deepEqual(ledgerCalls, ['course_101', 'course_202']);
  assert.match(host.document.querySelector('#content').innerHTML, /本次本地核对未发现老师替换或本地缺失/);

  // 错误态需安全转义并保留按钮可重试
  mode = 'error';
  host.document.querySelector('[data-check-material-ledger="course_202"]').dispatchEvent({type: 'click', bubbles: true});
  await drain(host);
  const errHtml = host.document.querySelector('#content').innerHTML;
  assert.match(errHtml, /核对失败：&lt;err_xss&gt;/);
  assert.ok(host.document.querySelector('[data-check-material-ledger="course_202"]'));

  // 切回 course_101 仍保留缓存结果
  host.location.hash = '#course?id=course_101&tab=files';
  await drain(host);
  assert.match(host.document.querySelector('#content').innerHTML, /疑似静默替换/);
  assert.equal(ledgerCalls.length, 3);
  console.log(JSON.stringify({status: 'PASS', ledgerCalls}));
})().catch((err) => { console.error(err); process.exit(1); });
"""
        res = subprocess.run([node, '-e', script], cwd=str(ROOT), text=True, capture_output=True, timeout=20)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)


if __name__ == '__main__':
    unittest.main()
