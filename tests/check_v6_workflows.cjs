'use strict';
/**
 * CampusKeep 6.x Atelier 端到端交互与不变量验收脚本（Playwright）。
 * 验证 CSP 零内联脚本/样式、亮暗双主题切换、官方事实与个人计划分离、
 * 新版核心工作流（今日指挥台、双轨任务、课程页、动态已读、资料库、离线档案导出、⌘K 命令面板）
 * 以及 1440px / 420px 零水平溢出。
 */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const path = require('node:path');
const fs = require('node:fs');
const cp = require('node:child_process');

const os = require('node:os');

const root = path.resolve(__dirname, '..');
const qaOut = fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()), 'ck-v6-e2e-'));

async function startFixtureServer() {
  const pyCode = `
import os, json, tempfile, socket, threading, http.server
from pathlib import Path
import sys
sys.path.insert(0, 'src')
import workbench_server, rc_runtime
import tools.build_demo as bd

d = Path(tempfile.mkdtemp(dir='${qaOut}'))
(d / 'data').mkdir()
(d / 'rec').mkdir()
cfg = {
    'data_root': str(d / 'data'),
    'rc_offline': True,
    'rc2_desktop': False,
    'demo_semester': True,
    'canvas_url': 'https://canvas.example.invalid',
    'recordings_root': str(d / 'rec'),
    'rc52': True,
    'rc53': True,
}
(d / 'config.json').write_text(json.dumps(cfg))
os.environ['CAMPUSKEEP_CONFIG'] = str(d / 'config.json')
bd.seed(d / 'data')
wb = workbench_server.Workbench(d / 'data', d / 'rec', '/nonexistent')
rc_runtime.configure(wb)

class BoundHandler(workbench_server.Handler):
    pass

server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), BoundHandler)
server.wb = wb
server.no_background = True
print(json.dumps({'port': server.server_address[1], 'root': str(d / 'data')}), flush=True)
server.serve_forever()
`;
  const proc = cp.spawn('python3', ['-c', pyCode], { cwd: root, stdio: ['ignore', 'pipe', 'pipe'] });
  let err = '';
  proc.stderr.on('data', (c) => { err += c.toString(); });
  const ready = await new Promise((resolve, reject) => {
    let buf = '';
    const timer = setTimeout(() => reject(new Error('fixture timeout: ' + err)), 12000);
    proc.stdout.on('data', (c) => {
      buf += c.toString();
      if (buf.includes('\n')) {
        clearTimeout(timer);
        resolve(JSON.parse(buf.split('\n')[0]));
      }
    });
    proc.once('exit', (code) => {
      clearTimeout(timer);
      reject(new Error(`fixture exited ${code}: ${err}`));
    });
  });
  return { proc, ...ready };
}

(async () => {
  const srv = await startFixtureServer();
  const base = `http://127.0.0.1:${srv.port}`;
  let browser;
  const pageErrors = [];
  const consoleErrors = [];
  let passed = 0;
  function check(cond, msg) {
    assert(cond, msg);
    passed += 1;
    console.log(`PASS [${passed}]: ${msg}`);
  }

  try {
    browser = await chromium.launch({
      headless: true,
      executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    });
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
    const page = await ctx.newPage();
    page.on('pageerror', (e) => pageErrors.push(e.message));
    page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()); });

    await page.goto(base + '/#overview');
    await page.waitForFunction(() => window.campuskeepPageReady === true);

    // 1. 基础渲染 & CSP 零内联脚本/样式
    const inlineScripts = await page.locator('script:not([src])').count();
    const inlineStyles = await page.locator('style, [style]').count();
    check(inlineScripts === 0, 'Zero inline <script> elements');
    check(inlineStyles === 0, 'Zero inline <style> or style="" attributes');
    check(await page.locator('.bento-metrics .metric-card').count() === 4, 'Today renders 4 Bento metric cards');
    check(await page.locator('.bento-metrics .metric-foot').count() === 0, 'Zero noisy .metric-foot secondary captions');
    check(await page.evaluate(() => document.querySelector('#subtitle')?.hidden === true), 'Global explanatory subtitle stays hidden');
    check(await page.locator('.pulse-strip .pulse-day').count() === 7, 'Today renders 7-day DDL workload pulse strip');
    check(await page.locator('.today-grid .today-aside').count() === 1, 'Today renders asymmetric 2-column layout');

    // 1.5 Pulse strip filter & Focus timer dock
    await page.locator('[data-pulse-day]').first().click();
    await page.waitForSelector('#pulse-clear');
    check(await page.locator('#pulse-clear').isVisible(), 'Clicking pulse day filters dashboard by day');
    await page.locator('#pulse-clear').click();
    await page.locator('[data-focus-task]').first().click();
    await page.waitForSelector('#focus-dock:not([hidden])');
    check(await page.locator('#focus-clock-val').textContent().then((s) => s.includes('25:')), 'Focus Pomodoro dock starts at 25:00');
    await page.locator('[data-focus-min="45"]').click();
    check(await page.locator('#focus-clock-val').textContent().then((s) => s.includes('45:')), 'Focus preset switches to 45m');
    await page.locator('#focus-stop').click();
    await page.waitForFunction(() => document.querySelector('#focus-dock')?.hidden === true);

    // 2. 一键切换 Midnight 深色主题并持久化
    await page.locator('#theme-toggle').click();
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'dark');
    check(await page.evaluate(() => document.documentElement.dataset.theme === 'dark'), 'Theme toggles cleanly to Midnight dark');
    await page.locator('#theme-toggle').click();
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'light');

    // 3. 个人计划：勾选完成不划掉未交 Canvas 作业标题
    await page.locator('#overview, .nav-label').first().isVisible();
    await page.locator('nav [data-page="tasks"]').click();
    await page.waitForSelector('.task-row');
    await page.locator('[data-task-tab="all"]').click();
    const unsubmittedTitle = await page.locator('.task-row').filter({ hasText: '未提交' }).first().locator('.row-title').textContent();
    await page.locator('.task-row').filter({ hasText: unsubmittedTitle }).first().locator('.check-circle').click();
    await page.waitForSelector('#undo-action', { timeout: 5000 });
    const hasStrike = await page.locator('.task-row').filter({ hasText: unsubmittedTitle }).first().evaluate((el) => el.classList.contains('is-struck'));
    check(!hasStrike, 'Completing personal progress never strikes out unsubmitted Canvas task');

    // Undo button works
    check(await page.locator('#undo-action').isVisible(), 'Undo banner visible after personal mutation');
    await page.locator('#undo-action').click();
    await page.waitForTimeout(250);

    // 4. 详情抽屉 3 Tab 与保存计划 + 脏草稿保护
    await page.locator('.task-row .task-row-main').first().click();
    await page.waitForSelector('.drawer');
    check(await page.locator('.workspace-tabs [data-drawer-tab]').count() === 3, 'Detail drawer renders 3 workspace tabs');
    await page.locator('.workspace-tabs [data-drawer-tab="plan"]').click();
    await page.locator('#personal-note-input').fill('v6 个人计划测试笔记');
    check(await page.locator('#save-state.is-dirty').count() === 1, 'Editing plan note marks draft dirty');
    await page.locator('#task-edit button[type="submit"]').click();
    await page.waitForFunction(() => document.querySelector('#save-state')?.textContent?.includes('已与本机同步'));
    check(true, 'Saving plan form persists clean state');
    await page.locator('[data-close-drawer]').click();
    await page.waitForFunction(() => !document.querySelector('.drawer'));

    // 4.5 Kanban Board toggle & status transition + ICS download verification
    await page.locator('[data-task-layout="board"]').click();
    await page.waitForSelector('.kanban-board');
    check(await page.locator('.kanban-col').count() === 4, 'Kanban board renders 4 workflow columns');
    await page.locator('.kanban-card [data-move-task]').first().click();
    await page.waitForTimeout(250);
    await page.locator('[data-task-layout="list"]').click();
    await page.waitForSelector('.task-row');

    const icsResp = await page.request.get(base + '/api/calendar.ics?mode=both');
    check(icsResp.status() === 200 && (await icsResp.text()).includes('BEGIN:VCALENDAR'), 'ICS calendar endpoint returns valid RFC 5545 payload');

    // 5. 新建个人待办
    await page.locator('[data-new-task]').first().click();
    await page.locator('#new-task-title').fill('复习数据库 B+ 树索引');
    await page.locator('#new-task-form button[type="submit"]').click();
    await page.waitForFunction(() => !document.querySelector('#modal[open]'));
    await page.locator('.task-row').filter({ hasText: '复习数据库 B+ 树索引' }).first().waitFor({ timeout: 5000 });
    check(await page.locator('.task-row').filter({ hasText: '复习数据库 B+ 树索引' }).count() === 1, 'Created personal task appears cleanly');

    // 6. 动态与全部已读 + 资料库 + 离线档案导出 + ⌘K
    await page.locator('nav [data-page="news"]').click();
    await page.waitForSelector('.update-item');
    if (await page.locator('#read-all-news').count() > 0) {
      await page.locator('#read-all-news').click();
      await page.waitForFunction(() => document.querySelectorAll('.update-item.unread').length === 0, { timeout: 8000 });
    }
    check(await page.locator('.update-item.unread').count() === 0, 'Mark all news read clears unread indicators');

    await page.locator('nav [data-page="files"]').click();
    await page.waitForSelector('.file-row');
    check(await page.locator('.file-ext-badge').count() >= 4, 'Files page renders styled file type badges');

    await page.locator('[data-page="settings"]').click();
    await page.waitForSelector('#archive-export-btn');
    await page.locator('#archive-export-btn').click();
    await page.waitForSelector('[data-reveal-archive]', { timeout: 10000 });
    check(await page.locator('[data-reveal-archive]').isVisible(), 'Semester archive export succeeds end-to-end');

    // 同步中心弹窗可正常打开与关闭
    await page.locator('#sync-open').click();
    await page.waitForSelector('#sync-modal-body');
    check(await page.locator('#sync-modal-body').isVisible(), 'Sync center modal opens cleanly');
    await page.locator('#modal [data-close-modal]').click();
    await page.waitForFunction(() => !document.querySelector('#modal[open]'));

    // Command palette open & Escape close
    await page.locator('#cmdk-trigger').click();
    await page.waitForSelector('#cmdk-dialog[open]');
    await page.locator('#cmdk-input').fill('机器学习');
    check(await page.locator('.cmdk-item').count() >= 1, 'Command palette filters courses & tasks');
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.querySelector('#cmdk-dialog[open]'));

    // 7. 响应式零水平溢出检查 (1440px & 420px)
    await page.locator('nav [data-page="overview"]').click();
    await page.waitForSelector('.bento-metrics');
    const overflow1440 = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    check(!overflow1440, 'Zero horizontal overflow at 1440px');
    await page.setViewportSize({ width: 420, height: 844 });
    await page.waitForTimeout(120);
    const overflow420 = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    check(!overflow420, 'Zero horizontal overflow at 420px mobile width');

    check(pageErrors.length === 0, `Zero page errors (${pageErrors.join('; ')})`);
    check(consoleErrors.length === 0, `Zero console errors (${consoleErrors.join('; ')})`);
    console.log(`ALL ${passed} E2E WORKFLOW CHECKS PASSED`);
  } finally {
    if (browser) await browser.close();
    srv.proc.kill('SIGTERM');
    fs.rmSync(qaOut, { recursive: true, force: true });
  }
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
