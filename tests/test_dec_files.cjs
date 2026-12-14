'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {Host, Event, fixture} = require('./starfleet_frontend_harness.cjs');

const courses = [{scope:'course_1', code:'CS101', name:'数据库'}, {scope:'course_2', code:'CS202', name:'算法'}];
const folders = [
  {key:'slides', scope:'course_1', name:'Slides'},
  {key:'week', scope:'course_1', name:'Week 2', parent_key:'slides'},
  {key:'labs', scope:'course_2', name:'Labs'},
];
const entries = [
  {key:'a', scope:'course_1', folder_key:'week', name:'Transactions.pdf', filename:'DB-Lecture05.pdf', status:'MISSING_LOCAL'},
  {key:'b', scope:'course_1', folder_key:'slides', name:'Review.pdf', status:'AVAILABLE'},
  {key:'c', scope:'course_2', folder_key:'labs', name:'Assignment Sorting.pdf', status:'VERSION_NOT_DOWNLOADED'},
  {key:'d', scope:'group_1', name:'Transactions.pdf', status:'VERSION_NOT_DOWNLOADED'},
];
const batch = '#batch-download-missing';

async function library(files = entries, reply, state = {}) {
  const posts = [];
  const h = new Host({state:{...fixture, courses, tasks:[], local_files:{entries:files, folders},
    desktop_sync:{...fixture.desktop_sync, status:'idle', course_scope:[1,2]}, ...state},
    fetch:async (url, opts, host) => {
      if (opts.method !== 'POST') return host.readOnlyFetch(url, opts);
      posts.push(JSON.parse(opts.body));
      if (reply) return reply(posts.at(-1));
      return {ok:true, json:async () => ({status:'running', total:1})};
    }});
  h.location.hash = '#files';
  await h.settle();
  h.search = async (value, id = '#file-search') => {
    const input = h.$(id);
    input.value = value;
    input.dispatchEvent(new Event('input', {bubbles:true}));
    h.clock.advance(120);
    await h.settle();
  };
  return {h, posts};
}

test('批量获取遵守搜索、分类与子目录范围，跳过未选课程和本地文件', async () => {
  const {h, posts} = await library();
  const all = {action:'download_course_files', consent:true};
  await h.click(batch);
  assert.deepEqual(posts.pop(), all);
  await h.search('trans');
  await h.click(batch);
  assert.deepEqual(posts.pop(), {...all, keys:['a']});
  await h.click('#reset-file-browse');
  await h.click('[data-file-cat=assignments]');
  await h.click(batch);
  assert.deepEqual(posts.pop(), {...all, keys:['c']});
  await h.click('[data-file-course=course_1]');
  await h.click(batch);
  assert.deepEqual(posts.pop(), {...all, scope:'course_1'});
  await h.click('.folder-card[data-file-folder=slides]');
  await h.click(batch);
  assert.deepEqual(posts.pop(), {...all, keys:['a']});
  const local = h.$('#file-only-avail');
  local.checked = true;
  local.dispatchEvent(new Event('change', {bubbles:true}));
  assert.equal(h.document.querySelector(batch), null);
});

test('搜索刷新期间禁止沿用旧批次，超出请求体限制时标明实际批量', async () => {
  const files = Array.from({length:1500}, (_, i) => ({...entries[0], key:i.toString(16).padStart(64, '0')}));
  const {h, posts} = await library(files);
  const input = h.$('#file-search');
  input.value = 'trans';
  input.dispatchEvent(new Event('input', {bubbles:true}));
  await h.click(batch);
  assert.equal(posts.length, 0);
  h.clock.advance(120);
  await h.settle();
  await h.click(batch);
  const body = posts.pop();
  assert.ok(Buffer.byteLength(JSON.stringify(body)) <= 100000);
  assert.equal(body.keys.length, 1491);
  assert.match(h.$(batch).textContent, /1491.*1500/);
});

test('课程页和资料库独立浏览，切换课程不继承隐藏的搜索或仅本地筛选', async () => {
  const {h} = await library();
  await h.click('[data-file-course=course_1]');
  await h.click('.folder-card[data-file-folder=slides]');
  const local = h.$('#file-only-avail');
  local.checked = true;
  local.dispatchEvent(new Event('change', {bubbles:true}));
  assert.ok(!h.document.querySelector('[data-file-folder=week]'));
  await h.search('Review');
  h.location.hash = '#course?id=course_2&tab=files';
  await h.settle();
  await h.click('.folder-card[data-file-folder=labs]');
  assert.ok(h.$('[data-file=c]'));
  h.location.hash = '#files';
  await h.settle();
  assert.equal(h.$('#file-search').value, 'Review');
  await h.click('#reset-file-browse');
  assert.ok(h.$('[data-file=b]'));
});

test('跨课程搜索可保留输入，资料库和全局检索均识别课程名、原文件名和多个关键词', async () => {
  const {h} = await library();
  await h.click('[data-file-course=course_1]');
  await h.search('CS202 sort');
  assert.ok(!h.document.querySelector('[data-file=c]'));
  await h.click('[data-file-course=""]');
  assert.ok(h.$('[data-file=c]'));
  h.document.getElementById = id => h.document.querySelector('#' + id);
  require('node:vm').runInContext(require('node:fs').readFileSync(require.resolve('../src/web/command-palette.js'), 'utf8'), h.context);
  for (const query of ['数据库 Trans', 'DB-Lecture05']) {
    await h.search(query);
    assert.ok(h.$('[data-file=a]'));
    h.window.CKCommandPalette.open();
    await h.search(query, '#cmdk-input');
    assert.equal(h.$('.cmdk-item strong').textContent, 'Transactions.pdf');
    h.window.CKCommandPalette.close();
  }
});

test('目录与查询均优先显示本机文件，再按文件名中的数字排序', async () => {
  const {h} = await library([10, 2, 1].map(n => ({...entries[0], key:String(n),
    name:`Slides ${n}.pdf`, status:n === 1 ? 'MISSING_LOCAL' : 'AVAILABLE'})));
  await h.click('[data-file-course=course_1]');
  await h.click('.folder-card[data-file-folder=slides]');
  await h.click('.folder-card[data-file-folder=week]');
  const names = () => h.document.querySelectorAll('.file-name-btn').map(el => el.textContent);
  const expected = ['Slides 2.pdf', 'Slides 10.pdf', 'Slides 1.pdf'];
  assert.deepEqual(names(), expected);
  await h.search('Slides');
  assert.deepEqual(names(), expected);
});

test('身份或路径不明时不提供获取入口，禁止打开也不会触发重新获取', async () => {
  const {h, posts} = await library([entries[1], {...entries[0], status:'UNSAFE_PATH'},
    {...entries[2], status:'AMBIGUOUS'}], () => ({ok:false, json:async () => ({error:'local_file_executable_blocked'})}));
  await h.search('.pdf');
  assert.match(h.$('#content').textContent, /文件记录冲突/);
  assert.match(h.$('#content').textContent, /本机路径异常/);
  for (const key of ['a','c']) {
    await h.window.CK.openFile(key);
    assert.ok(!h.document.querySelector(`[data-download=${key}]`));
    assert.equal(h.$('#modal').open, false);
  }
  await h.click('[data-file=b]');
  assert.equal(h.$('#modal').open, false);
  assert.match(h.$('#toast').textContent, /定位/);
  assert.deepEqual(posts, [{action:'open_local_file', key:'b'}]);
});
