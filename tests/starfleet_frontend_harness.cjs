'use strict';
// 纯内置行为宿主：执行完整 app.js，不替换路由、守卫、渲染函数或事件注册。
// 模拟边界：HTML 子集 DOM（无布局/CSS/原生控件）、异步历史队列、受控时钟、
// 内存 localStorage、合成只读 HTTP。未加载其他产品扩展脚本，无原生桥接。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'src/web/app.js'), 'utf8');
const html = fs.readFileSync(path.join(root, 'src/web/index.html'), 'utf8');
const base = 'http://campuskeep.synthetic';
const scope = 'course_synthetic/a b';
const key = scope + '/assignments/1';
const A = '#news', B = '#due', C = '#course?id=' + encodeURIComponent(scope);
const draft = '不能丢失的合成草稿';
const fixture = {
  token: 'synthetic', application: {channel: 'beta', notifications: 'disabled_for_channel'},
  courses: [{scope, code: 'TEST1001', name: '合成导航课程'}],
  tasks: [{key, scope, kind: 'canvas', title: '合成导航作业', course: 'TEST1001',
    status: 'todo', note: '已保存笔记', source: 'https://canvas.invalid/synthetic',
    source_due_at: '2099-12-01T15:59:00Z', personal_revision: '0'.repeat(64),
    // 导航夹具明确提供合成的新鲜来源证据，不绕过产品的待交分类门禁。
    deadline_authoritative: true,
    canvas_status: {state: 'unsubmitted', label: '未提交', current: true,
      observed_at: new Date().toISOString()}}],
  activities: [], workspace_preferences: {theme: 'system', setup_wizard_completed: true,
    auto_download_files: false},
  desktop_sync: {status: 'running', origin: 'https://canvas.invalid', course_catalog: [],
    connection: {status: 'saved'}}, auto_sync: {mode: 'manual'}, ai_settings: {enabled: false},
  file_sync: {status: 'idle'}, file_download: {status: 'idle'}, app_update: {policy: 'manual'}
};
const decode = s => String(s).replace(/&(?:amp|lt|gt|quot|#39|#10);/g,
  x => ({'&amp;':'&','&lt;':'<','&gt;':'>','&quot;':'"','&#39;':"'",'&#10;':'\n'}[x]));
class Event {
  constructor(type, options = {}) { Object.assign(this, {type, bubbles: false,
    cancelable: true, defaultPrevented: false}, options); }
  preventDefault() { if (this.cancelable) this.defaultPrevented = true; }
  stopPropagation() { this.stopped = true; }
}
class Target {
  constructor() { this.listeners = new Map(); }
  addEventListener(type, fn, options = {}) {
    const list = this.listeners.get(type) || [];
    list.push({fn, once: Boolean(options.once)}); this.listeners.set(type, list);
  }
  removeEventListener(type, fn) {
    this.listeners.set(type, (this.listeners.get(type) || []).filter(x => x.fn !== fn));
  }
  dispatchEvent(e) {
    if (!e.target) e.target = this;
    const chain = [this];
    if (e.bubbles) for (let p = this.parentNode; p; p = p.parentNode) chain.push(p);
    for (const node of chain) {
      e.currentTarget = node;
      for (const item of [...(node.listeners.get(e.type) || [])]) {
        if (!(node.listeners.get(e.type) || []).includes(item)) continue;
        if (item.once) node.removeEventListener(e.type, item.fn);
        const result = item.fn.call(node, e);
        if (result?.then) result.catch(err => node.host.errors.push(err));
      }
      if (e.stopped) break;
    }
    return !e.defaultPrevented;
  }
}
// 选择器只实现产品当前使用的标签、类、属性、后代及常见伪类；未知伪类明确拒绝。
function simple(node, selector) {
  let s = selector.trim();
  s = s.replace(/:not\(([^)]+)\)/g, (_, inner) => simple(node, inner) ? '__never__' : '');
  if (s.includes(':checked')) { if (!node.checked) return false; s = s.replace(':checked', ''); }
  if (s.includes(':focus')) { if (node.host.document.activeElement !== node) return false; s = s.replace(':focus', ''); }
  const attrs = [...s.matchAll(/\[([^\s\]^$*=]+)\s*(?:(\^=|\$=|\*=|=)\s*["']?([^\]"']*)["']?)?\]/g)];
  for (const [,name,op,want] of attrs) {
    const value = node.getAttribute(name);
    if (value === null) return false;
    if (op && !(op === '=' ? value === want : op === '^=' ? value.startsWith(want)
      : op === '$=' ? value.endsWith(want) : value.includes(want))) return false;
  }
  s = s.replace(/\[[^\]]*\]/g, '');
  if (s.includes(':')) throw Error('未支持选择器：' + selector);
  const id = s.match(/#([\w-]+)/); if (id && node.id !== id[1]) return false;
  for (const m of s.matchAll(/\.([\w-]+)/g)) if (!node.classList.contains(m[1])) return false;
  const tag = s.match(/^[\w-]+/); return !tag || node.tagName === tag[0].toUpperCase();
}
function matches(node, selector) {
  return selector.split(/,(?![^\[]*\])/).some(part => {
    const bits = part.trim().split(/\s+(?![^\[]*\])/);
    let current = node;
    if (!simple(current, bits.pop())) return false;
    while (bits.length) {
      const bit = bits.pop(); current = current.parentElement;
      while (current && !simple(current, bit)) current = current.parentElement;
      if (!current) return false;
    }
    return true;
  });
}
class Element extends Target {
  constructor(tag, host) {
    super(); this.host = host; this.tagName = tag.toUpperCase(); this.nodeType = 1;
    this.attrs = {}; this.dataset = {}; this.childNodes = []; this.parentNode = null;
    this.value = ''; this.selectionStart = 0; this.selectionEnd = 0;
    this.selectionDirection = 'none'; this.scrollTop = 0; this.style = {setProperty() {}};
    this.classList = {contains: c => this.className.split(/\s+/).includes(c),
      toggle: (c, force) => { const set = new Set(this.className.split(/\s+/).filter(Boolean));
        const add = force === undefined ? !set.has(c) : force;
        if (add) set.add(c); else set.delete(c); this.className = [...set].join(' '); return add; },
      add: (...cs) => cs.forEach(c => this.classList.toggle(c, true)),
      remove: (...cs) => cs.forEach(c => this.classList.toggle(c, false))};
  }
  get id() { return this.attrs.id || ''; }
  set id(v) { this.attrs.id = v; }
  get className() { return this.attrs.class || ''; }
  set className(v) { this.attrs.class = v; }
  get target() { return this.attrs.target || ''; }
  get name() { return this.attrs.name || ''; }
  get parentElement() { return this.parentNode instanceof Element ? this.parentNode : null; }
  get children() { return this.childNodes.filter(x => x.nodeType === 1); }
  get firstElementChild() { return this.children[0] || null; }
  get isConnected() { let p = this; while (p.parentNode) p = p.parentNode; return p === this.host.document; }
  get open() { return this.hasAttribute('open'); }
  get elements() { return Object.fromEntries(this.querySelectorAll('input,textarea,select,button').map(x => [x.name, x])); }
  getAttribute(k) { if (k.startsWith('data-')) return this.dataset[k.slice(5).replace(/-([a-z])/g, (_,c) => c.toUpperCase())] ?? null;
    return Object.hasOwn(this.attrs, k) ? this.attrs[k] : null; }
  hasAttribute(k) { return this.getAttribute(k) !== null; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k.startsWith('data-')) this.dataset[k.slice(5).replace(/-([a-z])/g, (_,c) => c.toUpperCase())] = String(v);
    if (k === 'value') this.value = String(v); if (k === 'checked') this.checked = true; }
  removeAttribute(k) { delete this.attrs[k]; }
  appendChild(n) { if (n.parentNode) n.remove(); this.childNodes.push(n); n.parentNode = this; return n; }
  remove() { if (!this.parentNode) return; this.detachFocus();
    const p = this.parentNode; p.childNodes.splice(p.childNodes.indexOf(this), 1); this.parentNode = null; }
  detachFocus() { const d = this.host.document; if (d && this.contains(d.activeElement)) {
    if (d.activeElement.composing) d.activeElement.compositionLost = true;
    d.activeElement = d.body;
  } }
  contains(n) { for (; n; n = n.parentNode) if (n === this) return true; return false; }
  matches(s) { return matches(this, s); }
  closest(s) { for (let p = this; p instanceof Element; p = p.parentNode) if (p.matches(s)) return p; return null; }
  querySelectorAll(s) { const found = []; const walk = p => { for (const x of p.children) {
    if (x.matches(s)) found.push(x); walk(x); } }; walk(this); return found; }
  querySelector(s) { return this.querySelectorAll(s)[0] || null; }
  get textContent() { return this.childNodes.map(x => x.textContent).join(''); }
  set textContent(v) { this.clear(); if (v) this.childNodes.push({nodeType: 3, textContent: String(v), parentNode: this}); }
  clear() { this.detachFocus(); for (const n of this.childNodes) n.parentNode = null; this.childNodes = []; }
  get innerHTML() { return this._html || ''; }
  set innerHTML(v) {
    this.clear(); this._html = String(v); const stack = [this];
    const tokens = String(v).replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, '').match(/<!--[\s\S]*?-->|<[^>]+>|[^<]+/g) || [];
    for (const token of tokens) {
      if (token.startsWith('<!--') || token.startsWith('<!')) continue;
      if (token.startsWith('</')) { const tag = token.slice(2, -1).trim().toUpperCase();
        for (let i = stack.length - 1; i > 0; i--) if (stack[i].tagName === tag) { stack.length = i; break; }
      } else if (token.startsWith('<')) {
        const tag = token.match(/^<([\w-]+)/)?.[1]; if (!tag) continue;
        const n = new Element(tag, this.host);
        const raw = token.slice(tag.length + 1, -1);
        for (const m of raw.matchAll(/([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) n.setAttribute(m[1], decode(m[2] ?? m[3] ?? m[4] ?? ''));
        stack.at(-1).appendChild(n);
        if (n.id === 'discard-draft-confirm' && this.isConnected) this.host.confirmations++;
        if (!/^(input|br|hr|img|meta|link|source|wbr|area|base|embed|param|col)$/i.test(tag) && !token.endsWith('/>')) stack.push(n);
      } else stack.at(-1).childNodes.push({nodeType: 3, textContent: decode(token), parentNode: stack.at(-1)});
    }
    for (const n of this.querySelectorAll('textarea')) n.value = n.textContent;
  }
  focus() { if (!this.isConnected) return; const d = this.host.document, old = d.activeElement;
    if (old === this) return; d.activeElement = this;
    if (old) old.dispatchEvent(new Event('focusout', {bubbles: true, relatedTarget: this}));
    this.dispatchEvent(new Event('focusin', {bubbles: true, relatedTarget: old})); }
  setSelectionRange(start, end, direction = 'none') { this.selectionStart = start; this.selectionEnd = end; this.selectionDirection = direction; }
  click() { if (this.disabled) return; const e = new Event('click', {bubbles: true});
    this.dispatchEvent(e);
    if (!e.defaultPrevented && this.tagName === 'A' && this.isConnected) this.host.location.href = this.getAttribute('href'); }
  showModal() { this.setAttribute('open', ''); this.priorFocus = this.host.document.activeElement;
    (this.querySelector('button,input') || this).focus(); }
  close() { if (!this.open) return; this.removeAttribute('open');
    if (this.priorFocus?.isConnected) this.priorFocus.focus();
    this.host.tasks.push(() => this.dispatchEvent(new Event('close'))); }
}
class Clock {
  constructor() { this.now = 0; this.next = 1; this.timers = new Map(); }
  set(fn, delay, repeat) { const id = this.next++; this.timers.set(id, {fn, at: this.now + Math.max(0, delay || 0), repeat}); return id; }
  clear(id) { this.timers.delete(id); }
  advance(ms) { this.now += ms; }
  runDue() { let count = 0; for (;;) {
    const pair = [...this.timers].filter(([, t]) => t.at <= this.now).sort((a,b) => a[1].at-b[1].at)[0];
    if (!pair) break; assert.ok(++count < 100, '定时器必须有界');
    const [id,t] = pair; if (t.repeat) t.at = this.now + t.repeat; else this.timers.delete(id); t.fn();
  } }
}
class History {
  constructor(host) { this.host = host; this.index = 0; this.next = 2;
    this.entries = [{id: 1, url: base + '/?fixture=route-state' + A, state: {foreign: 'preserve'}}]; }
  get state() { return structuredClone(this.entries[this.index].state); }
  get length() { return this.entries.length; }
  replaceState(state, _, url) { const e = this.entries[this.index]; e.state = structuredClone(state);
    if (url !== undefined) e.url = new URL(url, e.url).href; }
  pushState(state, _, url) { const href = new URL(url, this.host.location.href).href;
    assert.equal(new URL(href).origin, base); this.entries.splice(this.index + 1);
    this.entries.push({id: this.next++, url: href, state: structuredClone(state)}); this.index++; }
  go(delta) { assert.notEqual(delta, 0, '本门禁重载必须使用显式 reload'); this.host.tasks.push(() => {
    const index = this.index + delta; if (index < 0 || index >= this.entries.length) return;
    const oldURL = this.host.location.href; this.index = index;
    this.host.window.dispatchEvent(new Event('popstate', {state: this.state}));
    if (new URL(oldURL).hash !== new URL(this.host.location.href).hash)
      this.host.window.dispatchEvent(new Event('hashchange', {oldURL, newURL: this.host.location.href}));
  }); }
  back() { this.go(-1); }
  forward() { this.go(1); }
  snapshot() { return {index: this.index, entries: this.entries.map(({id,url,state}) => ({id,url,state: structuredClone(state)}))}; }
}
class Host {
  constructor(options = {}) { this.tasks = []; this.errors = []; this.requests = []; this.forbidden = [];
    this.confirmations = 0; this.storage = new Map(); this.session = new Map(); this.clock = new Clock();
    this.state = structuredClone(options.state || fixture);
    this.fetchImpl = options.fetch || this.readOnlyFetch.bind(this);
    this.history = new History(this);
    const host = this;
    this.location = {get href() { return host.history.entries[host.history.index].url; },
      set href(v) { const oldURL = this.href, url = new URL(v, oldURL).href;
        assert.equal(new URL(url).origin, base, '禁止外部导航'); if (url === oldURL) return;
        host.history.pushState(null, '', url);
        host.tasks.push(() => host.window.dispatchEvent(new Event('hashchange', {oldURL, newURL: url}))); },
      get hash() { return new URL(this.href).hash; }, set hash(v) { const u = new URL(this.href); u.hash = v; this.href = u.href; },
      get search() { return new URL(this.href).search; }, get origin() { return base; }};
    this.load();
  }
  async readOnlyFetch(url, options = {}) {
    const u = new URL(url, base); const method = options.method || 'GET';
    if (u.origin !== base || method !== 'GET' || !['/api/state','/api/live-status','/api/ping'].includes(u.pathname)) {
      this.forbidden.push({url: u.href, method});
      throw Error('未声明请求 ' + method + ' ' + u.href);
    }
    return {ok: true, json: async () => structuredClone(u.pathname === '/api/ping' ? {ok: true} : this.state)};
  }
  load() {
    this.window = new Target(); this.window.host = this;
    const d = new Element('document', this); this.document = d; d.nodeType = 9;
    d.innerHTML = html; d.documentElement = d.querySelector('html'); d.body = d.querySelector('body');
    assert.ok(d.body && d.documentElement); d.activeElement = d.body; d.scrollingElement = d.documentElement;
    d.createElement = tag => new Element(tag, this); d.visibilityState = 'visible';
    this.window.matchMedia = () => ({matches: false, addEventListener() {}});
    const fetch = async (url, options = {}) => {
      const u = new URL(url, base); const method = options.method || 'GET';
      this.requests.push({url: u.href, method});
      if (u.origin !== base) {
        this.forbidden.push({url: u.href, method}); throw Error('禁止外部请求 ' + method + ' ' + u.href);
      }
      return this.fetchImpl(u.href, options, this);
    };
    const storage = this.storage;
    const session = this.session;
    const webStorage = store => ({getItem: k => store.get(k) ?? null,
      setItem: (k,v) => store.set(k, String(v)), removeItem: k => store.delete(k),
      clear: () => store.clear(), key: i => [...store.keys()][i] ?? null,
      get length() { return store.size; }});
    const globals = {window: this.window, document: d, location: this.location, history: this.history,
      navigator: {platform: 'MacIntel', userAgent: 'Node VM behavior gate'},
      URL, URLSearchParams, AbortController, console, Event, fetch,
      localStorage: webStorage(storage), sessionStorage: webStorage(session),
      setTimeout: (fn,ms) => this.clock.set(fn,ms,0), clearTimeout: id => this.clock.clear(id),
      setInterval: (fn,ms) => this.clock.set(fn,ms,ms), clearInterval: id => this.clock.clear(id),
      requestAnimationFrame: fn => this.clock.set(fn,16,0),
      getComputedStyle: () => ({overflowY: 'visible'}),
    };
    Object.assign(this.window, globals); this.context = vm.createContext(globals);
    vm.runInContext(source, this.context, {filename: 'src/web/app.js', timeout: 1500});
  }
  async micro() { for (let i = 0; i < 20; i++) await Promise.resolve();
    if (this.errors.length) throw this.errors[0]; }
  async step() { const task = this.tasks.shift(); assert.ok(task, '应存在受控历史事件'); task(); await this.micro(); }
  async settle() { for (let i = 0; i < 100; i++) { await this.micro(); if (!this.tasks.length) this.clock.runDue();
    if (!this.tasks.length) { await this.micro(); if (!this.tasks.length) return; }
    if (this.tasks.length) await this.step(); } throw Error('事件队列未在界内收敛'); }
  $(s) { const n = this.document.querySelector(s); assert.ok(n, '应存在节点 ' + s); return n; }
  async click(s) { this.$(s).click(); await this.settle(); }
  submit(form) { assert.ok(form && form.isConnected, '只能提交当前连接的产品表单');
    const event = new Event('submit', {bubbles: true, cancelable: true}); form.dispatchEvent(event); return event; }
  at(hash) { assert.equal(this.location.hash, hash); const title = hash.startsWith('#course') ? '合成导航课程' : hash === A ? '动态' : hash === B ? '待交' : '资料';
    assert.equal(this.$('#title').textContent, title, '实际页面必须与路由一致'); }
  async openDraft() { await this.click('#content [data-task]');
    this.form = this.$('#task-edit'); this.content = this.$('#content').firstElementChild;
    this.input = this.$('#personal-note-input'); this.input.focus(); this.input.value = draft;
    this.input.setSelectionRange(2,7,'backward'); this.input.dispatchEvent(new Event('input', {bubbles: true}));
    await this.settle(); this.preserved(); }
  preserved(focus = true, content = true) { assert.ok(this.$('#task-edit') === this.form); assert.ok(this.form.isConnected);
    assert.equal(this.form.dataset.dirty, 'true'); assert.ok(this.$('#personal-note-input') === this.input);
    assert.equal(this.input.value, draft); assert.equal(this.input.selectionStart,2); assert.equal(this.input.selectionEnd,7);
    assert.equal(this.input.selectionDirection,'backward'); if (content) assert.ok(this.$('#content').firstElementChild === this.content);
    if (focus) assert.ok(this.document.activeElement === this.input); }
  clean() { assert.equal(this.document.querySelector('#task-edit'),null); assert.equal(this.document.querySelector('#drawer-layer .drawer'),null);
    assert.equal(this.$('#modal').open,false);
    if (this.form) { assert.equal(this.form.isConnected,false); assert.notEqual(this.document.activeElement,this.input); } }
  async move(delta, hash) { this.history.go(delta); await this.settle(); this.at(hash); this.clean(); }
  async cancel(hash,before,count) { assert.ok(this.$('#modal').open); const button = this.$('#modal').querySelectorAll('[data-close-modal]').find(x => x.textContent === '留下');
    assert.ok(button); button.click(); await this.settle(); this.at(hash); this.preserved();
    assert.deepEqual(this.history.snapshot(),before); assert.equal(this.confirmations,count); }
  async discard(hash) { const confirm = this.$('#discard-draft-confirm'); assert.ok(this.$('#modal').open);
    confirm.click(); confirm.click(); await this.settle(); this.at(hash); this.clean(); }
  reload() { assert.equal(this.tasks.length,0); this.clock.timers.clear(); this.load(); }
  finish() { assert.deepEqual(this.forbidden,[]); assert.equal(this.tasks.length,0);
    const timers = [...this.clock.timers.values()]; assert.ok(timers.every(t => t.repeat === 1500 || t.repeat === 15000), '不可残留一次性任务');
    this.clock.timers.clear(); assert.equal(this.clock.timers.size,0); }
}
async function run(scenario) {
  const h = new Host();
  try {
    await h.settle(); h.at(A);
    await h.click('nav a[data-page=due]'); h.at(B);
    await h.click('#course-nav a'); h.at(C);
    assert.equal(h.history.length,3); assert.equal(h.history.index,2);
    if (scenario === 'reload') { const before = h.history.snapshot(); h.reload(); await h.settle(); h.at(C); assert.deepEqual(h.history.snapshot(),before); }
    if (scenario === 'forward') await h.move(-1,B);
    const origin = scenario === 'forward' ? B : C;
    await h.openDraft(); const before = h.history.snapshot();
    if (scenario === 'polling') {
      const requestsBefore = h.requests.length;
      h.input.composing = true; h.input.dispatchEvent(new Event('compositionstart', {bubbles: true}));
      h.clock.advance(1500); await h.settle(); h.preserved(); assert.equal(h.input.compositionLost,undefined);
      assert.ok(h.requests.slice(requestsBefore).some(r => new URL(r.url).pathname === '/api/live-status'), '必须实际执行产品轮询');
      h.input.dispatchEvent(new Event('keydown',{bubbles:true,key:'Escape',isComposing:true})); await h.settle(); h.preserved();
      await h.window.CK.refresh(); await h.settle(); h.preserved();
      h.input.composing = false; h.input.dispatchEvent(new Event('compositionend',{bubbles:true})); await h.settle();
      h.preserved(true,false); assert.equal(h.confirmations,0);
      // 再覆盖主内容区正在输入时的后台刷新，不只覆盖抽屉的脏草稿分支。
      h.input.dispatchEvent(new Event('keydown',{bubbles:true,key:'Escape'})); await h.settle(); await h.discard(C);
      await h.click('nav a[data-page=due]');
      const search = h.$('#due-search'); search.focus(); search.value = '中文未完成';
      search.setSelectionRange(1,4,'forward'); search.composing = true;
      search.dispatchEvent(new Event('compositionstart',{bubbles:true}));
      search.dispatchEvent(new Event('input',{bubbles:true,isComposing:true}));
      for (let i=0;i<2;i++) {
        h.clock.advance(1500); await h.settle(); await h.window.CK.refresh(); await h.settle();
        assert.ok(h.$('#due-search') === search); assert.ok(search.isConnected);
        assert.ok(h.document.activeElement === search); assert.equal(search.value,'中文未完成');
        assert.equal(search.selectionStart,1); assert.equal(search.selectionEnd,4);
        assert.equal(search.compositionLost,undefined);
      }
      search.composing = false; search.dispatchEvent(new Event('compositionend',{bubbles:true})); await h.settle();
      assert.ok(h.$('#due-search') === search); assert.ok(h.document.activeElement === search);
    } else if (scenario === 'race') {
      // 两次用户后退排在自动恢复之前，不能用同步 go 掩盖错误恢复偏移。
      h.history.go(-1); h.history.go(-1);
      await h.step(); assert.equal(h.history.index,1); assert.equal(h.$('#modal').open,false);
      await h.step(); assert.equal(h.history.index,0);
      await h.settle(); await h.cancel(C,before,1);
      h.history.go(-1); h.history.go(-1); await h.settle(); await h.discard(B);
      assert.deepEqual(h.history.snapshot().entries,before.entries); assert.equal(h.history.index,1);
      assert.equal(h.confirmations,2);
      await h.move(-1,A); await h.move(1,B); await h.move(1,C); assert.equal(h.confirmations,2);
    } else if (scenario === 'internal' || scenario === 'parameters') {
      const target = scenario === 'internal' ? A : C + '&tab=files';
      const selector = scenario === 'internal' ? 'nav a[data-page=news]' : '#content a[href$="&tab=files"]';
      await h.click(selector); await h.cancel(C,before,1);
      await h.click(selector); await h.discard(target);
      const after = h.history.snapshot(); assert.deepEqual(after.entries.slice(0,-1),before.entries);
      assert.equal(after.entries.length,before.entries.length+1); assert.equal(after.index,before.index+1);
      assert.equal(after.entries[after.index].url,base+'/?fixture=route-state'+target); assert.equal(h.confirmations,2);
      await h.move(-1,C); await h.move(1,target);
      if (scenario === 'parameters') {
        const full = C + '&tab=files&query=a%2Bb%26c%3F&tag=one&tag=two&empty=';
        h.location.hash = full; await h.settle(); h.at(full);
        const saved = h.history.snapshot(); h.reload(); await h.settle(); h.at(full); assert.deepEqual(h.history.snapshot(),saved);
        await h.move(-1,target); await h.move(1,full); await h.move(-1,target);
      }
      // 在中间项新导航必须截断前进分支。
      await h.move(-1,C); await h.click('nav a[data-page=news]'); h.at(A);
      assert.equal(h.history.length,4); assert.equal(h.history.index,3);
      h.history.forward(); await h.settle(); h.at(A);
    } else {
      assert.ok(['back','forward','multi_step','reload'].includes(scenario),'未知场景');
      const delta = scenario === 'forward' ? 1 : scenario === 'multi_step' ? -2 : -1;
      const target = delta === 1 ? C : delta === -2 ? A : B;
      h.history.go(delta); await h.settle(); await h.cancel(origin,before,1);
      h.history.go(delta); await h.settle(); await h.discard(target);
      const after = h.history.snapshot(); assert.deepEqual(after.entries,before.entries); assert.equal(after.index,before.index+delta);
      assert.equal(h.confirmations,2);
      if (target === C) {await h.move(-1,B); await h.move(-1,A);} else if (target === B) await h.move(-1,A);
      await h.move(1,B); await h.move(1,C); await h.move(-1,B); assert.equal(h.confirmations,2);
      await h.click('#content [data-task]'); assert.equal(h.$('#personal-note-input').value,'已保存笔记'); assert.equal(h.$('#task-edit').dataset.dirty,'false');
    }
    h.finish();
    console.log(JSON.stringify({scenario,status:'PASS',confirmations:h.confirmations,
      engine:'node:vm/full-app',externalRequests:h.forbidden.length,actions:[],pendingTimers:h.clock.timers.size,
      history:h.history.snapshot()}));
  } finally { h.tasks.length=0; h.clock.timers.clear(); }
}
module.exports = {Host, Event, Element, fixture, base, scope, key, draft};

if (require.main === module) {
  run(process.argv[2]).catch(error => {console.error(error.stack); process.exitCode=1;});
}
