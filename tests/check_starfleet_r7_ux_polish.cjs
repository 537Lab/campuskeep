'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {Host, fixture} = require('./starfleet_frontend_harness.cjs');

async function main() {
  const checks = [];
  const check = (name, condition) => {
    assert.ok(condition, name);
    checks.push({name, pass: true});
  };
  const state = structuredClone(fixture);
  state.courses = [
    {scope: 'c1', code: 'CS5187', name: 'cs5187 Vision and Image'},
    {scope: 'c2', code: 'CS5351', name: '202627CS5351 Software Engineering'},
    {scope: 'c3', code: 'CS+5187', name: 'CS+5187 Special Code'},
    {scope: 'c4', code: 'CS5187', name: 'CS51870 Advanced Vision'},
  ];
  const task = (key, extra = {}) => ({...structuredClone(fixture.tasks[0]),
    key, scope: 'c1', course: 'CS5187', title: key, personal_revision: '0'.repeat(64), ...extra});
  state.tasks = [task('pending'), task('submitted', {canvas_status: {state: 'submitted'}}),
    task('graded', {canvas_status: {state: 'graded', grade_visibility: 'visible', raw: {score: 90}}})];
  const activity = (key, text) => ({key, scope: 'c1', course: 'CS5187', title: key,
    text, read: false, published_at: new Date().toISOString()});
  state.activities = [activity('english', 'Please submit the assignment ' + 'before the next scheduled lecture '.repeat(12)),
    activity('chinese', '请提交课程实验作业并检查结果。'.repeat(30)),
    activity('short', 'Please submit the report tomorrow.'),
    activity('mixed', '课程通知 ' + '提交实验'.repeat(80)),
    activity('emoji', '📚'.repeat(120)),
    {...activity('ai', ''), ai_summary: {status: 'ready', result: {summary: [{text: '课程公告摘要'.repeat(60)}]}}}];
  state.local_files = {entries: [
    {key: 'lecture', scope: 'c1', course: 'CS5187', name: 'Lecture.pdf', folder_key: 'root', status: 'AVAILABLE'},
    {key: 'exam', scope: 'c1', course: 'CS5187', name: 'Exam.pdf', folder_key: 'root', status: 'MISSING'},
  ], folders: [{key: 'root', scope: 'c1', name: 'Course files'}]};
  const atWeek = (weeks) => {
    const date = new Date();
    date.setDate(date.getDate() - ((date.getDay() + 6) % 7) + 7 * weeks);
    date.setHours(10, 0, 0, 0);
    return date.toISOString();
  };
  state.timetable = {entries: [], canvas_events: [
    {id: 'far', title: '远期日程', start_at: atWeek(12), course_scope: 'c1'},
    {id: 'nearest', title: '最近日程', start_at: atWeek(-1), course_scope: 'c1'},
    {id: 'invalid', title: '无效日期', start_at: 'invalid'},
  ]};
  const h = new Host({state});
  try {
    await h.settle();
    const go = async (hash) => { h.location.hash = hash; await h.settle(); };
    const close = async () => { await h.click('#drawer-layer [data-close-drawer]'); };
    const forbidden = new RegExp(['待' + '核对', '历史' + '截止', '需核对' + '来源', '暂无已核实的近期' + '提交截止'].join('|'));
    check('app.js 不含禁用防御文案（包括注释）', !forbidden.test(fs.readFileSync(path.join(__dirname, '../src/web/app.js'), 'utf8')));

    for (const [scope, expected] of [['c1', 'Vision and Image'], ['c2', 'Software Engineering'],
      ['c3', 'Special Code'], ['c4', 'CS51870 Advanced Vision']]) {
      await go('#course?id=' + scope);
      check('课程标题去重、大小写和正则边界：' + scope, h.$('#title').textContent === expected);
    }
    await go('#course?id=c1');
    check('单课作业卡不重复课程徽标', h.document.querySelectorAll('#content .due-card .course-badge').length === 0);
    for (const key of ['submitted', 'graded']) {
      const card = h.$(`[data-card-task="${key}"]`);
      check('单课已提交卡仅一处绿色状态：' + key, card.querySelectorAll('.is-good').length === 1 && !card.textContent.includes('已交'));
    }
    check('成绩仍可见', h.$('[data-card-task="graded"] .countdown-badge').textContent === '90 分');

    await go('#due');
    check('待交页保留课程徽标', h.$('[data-card-task="pending"] .course-badge').textContent === 'CS5187');
    for (const selector of ['[data-card-task="pending"]', '[data-card-task="pending"] .due-card-right', '[data-card-task="pending"] .due-meta-line']) {
      await h.click(selector);
      check('卡片空白或非控件区域打开详情：' + selector, Boolean(h.document.querySelector('#task-edit')));
      await close();
    }
    // 在真实卡片中加入各种控件，验证委托边界；不替换产品点击处理器。
    for (const [tag, attr] of [['button', ''], ['a', ''], ['input', ''], ['label', ''], ['select', ''],
      ['textarea', ''], ['span', 'class=due-check'], ['span', 'data-action=synthetic']]) {
      const card = h.$('[data-card-task="pending"]');
      const node = h.document.createElement(tag);
      if (attr) { const [name, value] = attr.split('='); node.setAttribute(name, value); }
      card.querySelector('[data-task]').appendChild(node);
      node.click();
      await h.settle();
      check('控件点击不触发卡片详情：' + tag + attr, h.document.querySelector('#task-edit') === null);
      node.remove();
    }
    await h.click('[data-due-tab=submitted]');
    check('待交已提交分栏仅一处状态标', h.$('[data-card-task="submitted"]').querySelectorAll('.is-good').length === 1);
    await h.click('[data-due-tab=pending]');
    await h.click('[data-card-task="pending"]');

    // clean 表单尚未 dirty 时也必须保护；覆盖 live-status 及完成后全量 refresh。
    const note = h.$('#personal-note-input');
    note.focus();
    note.value = '正在输入且尚未触发 input';
    note.setSelectionRange(2, 8, 'backward');
    check('焦点保护夹具为未修改表单', h.$('#task-edit').dataset.dirty !== 'true');
    const beforePolls = h.requests.filter(r => r.url.includes('/api/live-status')).length;
    h.clock.advance(1500);
    await h.settle();
    check('真实定时轮询保留 clean 抽屉节点焦点和选区',
      h.requests.filter(r => r.url.includes('/api/live-status')).length > beforePolls
      && h.$('#personal-note-input') === note && h.document.activeElement === note
      && note.value === '正在输入且尚未触发 input' && note.selectionStart === 2
      && note.selectionEnd === 8 && note.selectionDirection === 'backward');
    for (const tag of ['input', 'select', 'contenteditable']) {
      const node = h.document.createElement(tag === 'contenteditable' ? 'div' : tag);
      if (tag === 'contenteditable') node.setAttribute('contenteditable', 'true');
      h.$('#drawer-layer .drawer').appendChild(node);
      node.focus();
      h.clock.advance(1500);
      await h.settle();
      check('轮询保护抽屉编辑控件：' + tag, node.isConnected && h.document.activeElement === node);
      node.remove();
    }
    note.focus();
    h.state.desktop_sync.status = 'success';
    h.clock.advance(1500);
    await h.settle();
    check('同步结束触发全量刷新仍保留抽屉输入', h.$('#personal-note-input') === note && h.document.activeElement === note);
    await close();

    await go('#news');
    for (const key of ['english', 'chinese', 'ai', 'mixed']) {
      const digest = h.$(`[data-news="${key}"] .news-digest`).textContent;
      check('长动态统一追加省略号：' + key, digest.endsWith('…') && Array.from(digest).length <= 211);
    }
    check('英文摘要不截断单词', /\slecture…$|\sscheduled…$|\snext…$|\sthe…$|\sbefore…$/.test(h.$('[data-news="english"] .news-digest').textContent));
    check('短摘要原样保留', h.$('[data-news="short"] .news-digest').textContent === state.activities[2].text);
    check('混合摘要保留字符上限内的正文', Array.from(h.$('[data-news="mixed"] .news-digest').textContent).length === 211);
    check('摘要长度按完整Unicode字符计算', h.$('[data-news="emoji"] .news-digest').textContent === '📚'.repeat(120));
    check('未读操作明确标为已读', h.$('[data-read="english"]').textContent === '标为已读');
    h.fetchImpl = async (url, options = {}) => {
      if (new URL(url).pathname === '/api/action') {
        const body = JSON.parse(options.body);
        assert.equal(body.action, 'activity_read');
        assert.equal(body.key, 'english');
        assert.equal(body.read, true);
        h.state.activities[0].read = true;
        return {ok: true, json: async () => ({ok: true})};
      }
      return h.readOnlyFetch(url, options);
    };
    await h.click('[data-read="english"]');
    check('真实标为已读操作更新状态与反向文案', h.$('[data-read="english"]').textContent === '标为未读');

    await go('#files');
    check('资料页移除顶部冗余课程胶囊', h.document.querySelector('#content .toolbar-wrap [data-file-course]') === null);
    check('资料搜索筛选文件夹树保留', Boolean(h.document.querySelector('#file-search'))
      && Boolean(h.document.querySelector('#file-only-avail')) && h.document.querySelectorAll('.folder-pane [data-file-cat]').length === 4);
    await h.click('.folder-pane [data-file-course=c1]');
    await h.click('.folder-pane [data-file-folder=root]');
    check('文件夹仍可进入并展示文件', Boolean(h.document.querySelector('#content [data-file=lecture]')));
    await h.click('.folder-pane [data-file-cat=exams]');
    check('分类筛选保留', !h.document.querySelector('#content [data-file=lecture]') && h.$('.files-main-pane').textContent.includes('Exam.pdf'));

    await go('#timetable');
    check('空周保留七天时间网格和跳周按钮', h.document.querySelectorAll('.tt-day-col').length === 7
      && h.document.querySelectorAll('.tt-hour-label').length === 14 && h.$('#tt-nearest-week').textContent === '跳到最近有日程的一周');
    const css = fs.readFileSync(path.join(__dirname, '../src/web/app.css'), 'utf8');
    check('时间网格被现有横向滚动容器包裹', /\.tt-board\s*\{[^}]*overflow-x:\s*auto/.test(css)
      && h.$('.tt-body').closest('.tt-board') === h.$('.tt-board'));
    await h.click('#tt-nearest-week');
    check('跳到距离今天最近日程所在周而非数组首项', h.$('.tt-block-title').textContent === '最近日程'
      && h.document.querySelector('#tt-nearest-week') === null);
    await h.click('[data-tt-week="1"]');
    await h.click('[data-tt-week="1"]');
    await h.click('#tt-nearest-week');
    check('从其他周跳转仍以今天为基准', h.$('.tt-block-title').textContent === '最近日程');
    await h.click('[data-tt-week="0"]');
    const thisWeekAt = (day, hour, minute) => {
      const date = new Date(atWeek(0));
      date.setDate(date.getDate() + day);
      date.setHours(hour, minute, 0, 0);
      return date.toISOString();
    };
    h.state.timetable = {entries: [], canvas_events: Array.from({length: 6}, (_, i) => ({
      id: 'late-' + i, title: '周日截止 ' + i, start_at: thisWeekAt(6, 23, 59), course_scope: 'c1',
    }))};
    await h.window.CK.refresh(); await h.settle();
    const edgeRow = h.$('.tt-allday-row');
    check('周日23:59六条日程全部显示在表头下的周日列', edgeRow.children.length === 8
      && edgeRow.children[7].querySelectorAll('.tt-allday-chip').length === 6
      && edgeRow.children[7].textContent.includes('23:59')
      && edgeRow.children[7].textContent.includes('周日截止 5')
      && h.document.querySelectorAll('.tt-block').length === 0
      && !h.document.querySelector('.tt-empty-hint') && !h.document.querySelector('#tt-nearest-week'));
    check('晚间日程保留课程跳转动作', h.$('.tt-allday-chip').dataset.go === 'course?id=c1');
    h.state.timetable.canvas_events.push(
      {id: 'early', title: '清晨', start_at: thisWeekAt(0, 7, 59)},
      {id: 'all-day', title: '全天活动', all_day: true, start_at: thisWeekAt(1, 10, 0)},
      {id: 'opening', title: '八点课程', start_at: thisWeekAt(2, 8, 0)},
      {id: 'closing', title: '晚间边界', start_at: thisWeekAt(3, 22, 0)},
    );
    await h.window.CK.refresh(); await h.settle();
    check('全天和网格外边界归入紧凑行，八点日程保留时间块',
      h.document.querySelectorAll('.tt-allday-chip').length === 9
      && h.$('.tt-allday-row').textContent.includes('全天 · 全天活动')
      && h.document.querySelectorAll('.tt-block').length === 1
      && h.$('.tt-block-title').textContent === '八点课程');
    h.state.timetable = {entries: [], canvas_events: []};
    await h.window.CK.refresh(); await h.settle();
    check('完全空课表仍有网格和导入入口', h.document.querySelectorAll('.tt-day-col').length === 7
      && Boolean(h.document.querySelector('#tt-import-ics-inline')) && !h.document.querySelector('#tt-nearest-week'));

    await go('#settings?tab=sync');
    assert.deepEqual(h.document.querySelectorAll('[data-set-auto-sync=periodic]').map(n => Number(n.dataset.syncInterval)), [30, 60, 120, 240]);
    check('同步频率按30/60/120/240排序', true);
    const messages = [];
    h.window.webkit = {messageHandlers: {campuskeepAppearance: {postMessage: message => messages.push(message.theme)}}};
    h.state.workspace_preferences.theme = 'system';
    await h.window.CK.refresh(); await h.settle();
    check('跟随系统通知外观桥', messages.at(-1) === 'system');
    h.fetchImpl = async (url, options = {}) => {
      if (new URL(url).pathname === '/api/action') {
        const body = JSON.parse(options.body);
        assert.equal(body.action, 'workspace_preferences');
        h.state.workspace_preferences.theme = body.theme;
        return {ok: true, json: async () => ({ok: true})};
      }
      return h.readOnlyFetch(url, options);
    };
    await h.click('#theme-toggle');
    check('真实主题按钮通知 macOS 外观桥', messages.at(-1) === 'dark' && h.document.documentElement.dataset.theme === 'dark');
    h.window.webkit.messageHandlers.campuskeepAppearance.postMessage = () => { throw Error('synthetic bridge failure'); };
    await h.click('#theme-toggle');
    check('外观桥抛错仍可切换主题', h.document.documentElement.dataset.theme === 'light');
    delete h.window.webkit;
    await h.click('#theme-toggle');
    check('非macOS环境安全切换', h.document.documentElement.dataset.theme === 'dark');
    check('当前页面不含禁用文案且无外部请求', !forbidden.test(h.$('#content').textContent) && h.forbidden.length === 0);
    check('无脚本错误', h.errors.length === 0);
    console.log(JSON.stringify({status: 'PASS', engine: 'node:vm/full-app.js',
      scope: '模拟 DOM、轮询及原生桥消息；不等于真实布局与原生验收', externalRequests: h.forbidden.length, checks}));
  } finally {
    h.clock.timers.clear();
    h.tasks.length = 0;
  }
}

main().catch(error => { console.error(error.stack || error); process.exitCode = 1; });
