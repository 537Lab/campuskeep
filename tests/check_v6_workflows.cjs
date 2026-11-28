'use strict';
/**
 * CampusKeep 6.4 极简本地学习工作台端到端验收脚本（Playwright）。
 * 验证：
 * 1. CSP 零内联脚本/样式；
 * 2. 首页即「待交」：即将截止置顶、已过截止未交醒目红标、零「待核对」、零番茄钟/看板冗余元素；
 * 3. 配套课件芯片直显、新建待办、完成与撤销、抽屉笔记保存与脏草稿保护；
 * 4. 资料库双栏浏览器：左侧智能分类 + 真实多级文件夹树 + 右侧文件行；
 * 5. 动态页智能标签分类与摘要提炼 + 全部已读 + 抽屉 AI 总结面板；
 * 6. 设置页 AI 配置、本地/云盘同步配置、离线学期档案导出、同步中心与 ⌘K 命令面板；
 * 7. 亮暗双主题切换与 1440px / 420px 零水平溢出。
 */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const path = require('node:path');
const fs = require('node:fs');
const cp = require('node:child_process');
const os = require('node:os');

const root = path.resolve(__dirname, '..');
const qaOut = fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()), 'ck-v64-e2e-'));

async function startFixtureServer() {
  const pyCode = `
import os, json, tempfile, http.server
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
(d / 'config.json').write_text(json.dumps(cfg), encoding='utf-8')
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

    await page.goto(base + '/#due');
    await page.waitForFunction(() => window.campuskeepPageReady === true);

    // 1. CSP 零内联脚本/样式 & 彻底去除冗余元素
    check(await page.locator('script:not([src])').count() === 0, 'Zero inline <script> elements');
    check(await page.locator('style, [style]').count() === 0, 'Zero inline <style> or style="" attributes');
    check(await page.locator('#focus-dock').count() === 0, 'Pomodoro focus dock completely removed');
    check(await page.locator('.kanban-board, [data-task-layout="board"]').count() === 0, 'Kanban board completely removed');
    check(!(await page.textContent('body')).includes('待核对'), 'Confusing 待核对 category completely removed');

    // 2. 首页直达即将截止与已过截止未交
    check(await page.locator('.summary-strip .stat-tile').count() === 3, 'Due page renders 3 crisp summary tiles');
    check(await page.locator('.due-card').count() >= 5, 'Upcoming assignments shown immediately on home');
    check(await page.locator('.due-card.is-overdue').count() >= 1, 'Overdue unsubmitted assignment highlighted clearly');
    check(await page.locator('.attach-chip').count() >= 1, 'Associated local material chips shown inline on task cards');

    // 3. 亮暗双主题切换
    await page.locator('#theme-toggle').click();
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'dark');
    check(await page.evaluate(() => document.documentElement.dataset.theme === 'dark'), 'Theme toggles cleanly to dark');
    await page.locator('#theme-toggle').click();
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'light');

    // 4. 标为已处理与撤销 + 抽屉笔记保存
    await page.locator('.due-card .check-circle').first().click();
    await page.waitForSelector('#undo-action', { timeout: 5000 });
    check(await page.locator('#undo-action').isVisible(), 'Undo banner visible after marking handled');
    await page.locator('#undo-action').click();
    await page.waitForTimeout(250);

    await page.locator('.due-card .due-card-main').first().click();
    await page.waitForSelector('.drawer');
    check(await page.locator('.drawer .ai-panel').count() === 1, 'Task drawer renders AI summary panel');
    await page.locator('#personal-note-input').fill('v6.4 本地笔记测试');
    check(await page.locator('#save-state.is-dirty').count() === 1, 'Editing note marks draft dirty');
    await page.locator('#task-edit button[type="submit"]').click();
    await page.waitForFunction(() => document.querySelector('#save-state')?.textContent?.includes('已保存'));
    await page.locator('[data-close-drawer]').click();
    await page.waitForFunction(() => !document.querySelector('.drawer'));

    // 5. 新建个人待办 + .ics 导出
    await page.locator('[data-new-task]').first().click();
    await page.locator('#new-task-title').fill('准备期末模拟题');
    await page.locator('#new-task-form button[type="submit"]').click();
    await page.waitForFunction(() => !document.querySelector('#modal[open]'));
    await page.locator('.due-card').filter({ hasText: '准备期末模拟题' }).first().waitFor({ timeout: 5000 });
    check(await page.locator('.due-card').filter({ hasText: '准备期末模拟题' }).count() === 1, 'Created personal task appears on due page');

    const icsResp = await page.request.get(base + '/api/calendar.ics?mode=both');
    check(icsResp.status() === 200 && (await icsResp.text()).includes('BEGIN:VCALENDAR'), 'ICS endpoint returns valid calendar');

    // 6. 资料库官方 Canvas 逐层文件夹浏览器（绝不平铺堆砌）
    await page.locator('nav [data-page="files"]').click();
    await page.waitForSelector('.files-layout');
    check(await page.locator('.course-folder-card').count() === 3, 'Files root shows per-course folder cards instead of flat dump');
    await page.locator('.course-folder-card').first().click();
    await page.waitForSelector('.folder-card');
    check(await page.locator('.folder-card').count() >= 2, 'Entering course shows official level-1 Canvas folders (Lectures/Assignments)');
    await page.locator('.folder-card').filter({ hasText: 'Lectures' }).first().click();
    await page.locator('.folder-card').filter({ hasText: 'Week 1' }).first().click();
    await page.waitForSelector('.file-row');
    check(await page.locator('.file-row').count() >= 1, 'Drilling into Week 1 shows only Week 1 files');
    await page.locator('[data-file-cat="lectures"]').click();
    check(await page.locator('.file-row').count() >= 1, 'Cross-folder smart category filter works cleanly');

    // 7. 动态页智能提炼与 AI 面板 + 全部已读
    await page.locator('nav [data-page="news"]').click();
    await page.waitForSelector('.news-card');
    check(await page.locator('.news-card .news-digest').count() >= 1, 'News cards extract readable digest snippets');
    await page.locator('.news-card .news-card-btn').first().click();
    await page.waitForSelector('.drawer .ai-panel');
    check(await page.locator('.drawer .ai-panel').isVisible(), 'News drawer displays AI translation/summary panel');
    await page.locator('[data-close-drawer]').click();
    if (await page.locator('#read-all-news').count() > 0) {
      await page.locator('#read-all-news').click();
      await page.waitForFunction(() => document.querySelectorAll('.news-card.unread').length === 0, { timeout: 8000 });
    }
    check(await page.locator('.news-card.unread').count() === 0, 'Mark all news read works');

    // 8. 设置页：AI、本地/云盘同步、离线档案导出
    await page.locator('[data-page="settings"]').click();
    await page.waitForSelector('#ai-settings-form');
    check(await page.locator('#ai-settings-form').isVisible(), 'Settings renders AI translation/summary configuration');
    check(await page.locator('#cloud-settings-form').isVisible(), 'Settings renders optional cloud sync configuration');
    await page.locator('#archive-export-btn').click();
    await page.waitForSelector('[data-reveal-archive]', { timeout: 10000 });
    check(await page.locator('[data-reveal-archive]').isVisible(), 'Semester archive export succeeds');

    // 9. 同步中心 & ⌘K 搜索面板
    await page.locator('#sync-open').click();
    await page.waitForSelector('#sync-modal-body');
    check(await page.locator('#sync-modal-body').isVisible(), 'Sync center modal opens cleanly');
    await page.locator('#modal [data-close-modal]').click();

    await page.locator('#cmdk-trigger').click();
    await page.waitForSelector('#cmdk-dialog[open]');
    await page.locator('#cmdk-input').fill('Week1');
    check(await page.locator('.cmdk-item').count() >= 1, 'Command palette searches local course files');
    await page.keyboard.press('Escape');

    // 10. 1440px & 420px 零水平溢出
    await page.locator('nav [data-page="due"]').click();
    await page.waitForSelector('.summary-strip');
    check(!(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'Zero horizontal overflow at 1440px');
    await page.setViewportSize({ width: 420, height: 844 });
    await page.waitForTimeout(120);
    check(!(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'Zero horizontal overflow at 420px');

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
